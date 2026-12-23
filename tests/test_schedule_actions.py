"""Schedules that fade off ("sleep:15|30|45|60") and on or off for some lights (the "lights" field: "all",
"pc", "room" or "group:<name>"): what is accepted and refused, that an old entry stays as it was, that the fade
starts at its time and once a day, that only the chosen lights switch and lights you leave alone stay, that a
removed group does nothing but say so, that Someone's home mode skips them, and how the log and "What's
switched on" word them. No real devices: the lights are fakes and nothing is started."""
import datetime
import logging
import tempfile
import unittest
from pathlib import Path

from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview

ALIVE = type("Alive", (), {"is_alive": lambda self: True})()
EVERY = list(range(7))
MONDAY = datetime.datetime(2026, 11, 30, 23, 0, 10)      # (a Monday)
IDS = ("fan", "ram", "lamp", "strip", "bed")


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m.sun_times = lambda day: ("07:00", "17:30")
        for dev_id, group in (("fan", "pc"), ("ram", "pc"), ("lamp", "room"), ("strip", "room"), ("bed", "room")):
            self.m._register(FakeLight(dev_id, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#000001", "brightness": 50})
        self.m.sleep._thread = ALIVE      # (no timer thread: the fade is looked at, not run)
        self.fired = {}

    def tearDown(self):
        self.m.sleep.cancel()
        self.m._stop.set()
        self.tmp.cleanup()

    def put(self, *items):
        self.config.data["schedules"] = list(items)

    def entry(self, action, lights=None, time="23:00", **more):
        item = {"time": time, "days": EVERY, "action": action, "enabled": True, **more}
        if lights is not None:
            item["lights"] = lights
        return item

    def on(self, *ids):
        return {i: self.m.states[i].on for i in ids}

    def switch(self, on, *ids):
        self.m.update(list(ids), {"on": on})

    def tick(self, now=MONDAY):
        self.m.run_schedules(now, self.fired)


class Validation(Base):
    def saved(self, *items):
        self.m.set_schedules(list(items))
        return self.config.data["schedules"]

    def test_every_fade_off_is_accepted(self):
        for minutes in (15, 30, 45, 60):
            got = self.saved(self.entry(f"sleep:{minutes}"))
            self.assertEqual(got[0]["action"], f"sleep:{minutes}")

    def test_other_fade_times_and_shapes_are_refused(self):
        for bad in ("sleep:10", "sleep:", "sleep:30x", "sleep", "fade:30", "sleep:-15", "sleep:90"):
            with self.assertRaises(ValueError, msg=bad) as e:
                self.saved(self.entry(bad))
            self.assertEqual(str(e.exception), "Choose what should happen")

    def test_a_fade_off_keeps_no_lights_field(self):
        self.assertNotIn("lights", self.saved(self.entry("sleep:30", "room"))[0])

    def test_every_lights_value_is_accepted_for_on_and_off(self):
        self.m.create_group("Desk", ["lamp", "strip"])
        for action in ("on", "off"):
            for lights in ("pc", "room", "group:Desk"):
                self.assertEqual(self.saved(self.entry(action, lights))[0]["lights"], lights)

    def test_all_is_the_default_and_is_not_stored(self):
        self.assertNotIn("lights", self.saved(self.entry("off", "all"))[0])
        self.assertNotIn("lights", self.saved(self.entry("off"))[0])

    def test_a_group_is_stored_with_its_real_spelling(self):
        self.m.create_group("Desk", ["lamp"])
        self.assertEqual(self.saved(self.entry("off", "group:desk"))[0]["lights"], "group:Desk")

    def test_a_group_that_is_not_there_is_kept_so_the_window_can_show_it(self):
        self.assertEqual(self.saved(self.entry("off", "group:Gone"))[0]["lights"], "group:Gone")

    def test_bad_lights_values_are_refused_plainly(self):
        for bad in ("garage", "", "group:", "group:   ", "PC", 5, None, ["pc"], True, "group:" + "x" * 25):
            with self.assertRaises(ValueError, msg=repr(bad)) as e:
                self.saved({"time": "23:00", "action": "off", "lights": bad})
            self.assertTrue(str(e.exception), repr(bad))
        with self.assertRaises(ValueError) as e:
            self.saved(self.entry("off", "garage"))
        self.assertEqual(str(e.exception), "Choose which lights: all, the PC's, the room's or one of your groups")

    def test_lights_for_another_action_are_dropped_not_refused(self):
        self.assertNotIn("lights", self.saved(self.entry("show", "nonsense"))[0])
        self.assertNotIn("lights", self.saved(self.entry("preset:Cozy", "room"))[0])

    def test_a_refused_save_changes_nothing(self):
        self.put(self.entry("off"))
        with self.assertRaises(ValueError):
            self.saved(self.entry("on", "pc"), self.entry("off", "garage"))
        self.assertEqual(self.config.data["schedules"], [self.entry("off")])

    def test_a_date_entry_takes_lights_and_a_fade(self):
        got = self.saved(self.entry("off", "room", date="12-24"), self.entry("sleep:45", date="12-24", time="22:00"))
        self.assertEqual({s["action"]: s.get("lights") for s in got}, {"off": "room", "sleep:45": None})
        self.assertTrue(all(s["date"] == "12-24" for s in got))

    def test_old_entries_are_unchanged(self):
        old = [{"time": "23:00", "days": [0, 1], "action": "off", "enabled": True},
               {"time": "07:00", "days": EVERY, "action": "on", "enabled": False},
               {"time": "sunset", "offset": -30, "days": EVERY, "action": "preset:Cozy", "enabled": True},
               {"time": "06:30", "days": EVERY, "action": "wake:30", "enabled": True}]
        got = self.saved(*old)
        self.assertEqual(sorted(got, key=lambda s: s["time"]), sorted(old, key=lambda s: s["time"]))

    def test_a_renamed_group_is_followed(self):
        self.m.create_group("Desk", ["lamp"])
        self.saved(self.entry("off", "group:Desk"))
        self.m.rename_group("Desk", "Office")
        self.assertEqual(self.config.data["schedules"][0]["lights"], "group:Office")


class FadeOff(Base):
    def test_it_starts_the_sleep_timer_at_its_time_not_early(self):
        self.put(self.entry("sleep:30"))
        self.tick(datetime.datetime(2026, 11, 30, 22, 59, 50))
        self.assertFalse(self.m.sleep.active)
        self.tick(MONDAY)
        self.assertTrue(self.m.sleep.active)
        self.assertAlmostEqual(self.m.sleep.until - self.m.sleep.started, 30 * 60, delta=1)
        self.assertEqual(self.m.sleep.describe()["lights"], 5)

    def test_it_is_the_same_as_starting_the_timer_by_hand(self):
        calls = []
        self.m.sleep.start = calls.append
        self.m.run_action("sleep:45")
        self.assertEqual(calls, [45])

    def test_it_runs_once_that_day(self):
        calls = []
        self.m.sleep.start = calls.append
        self.put(self.entry("sleep:15"))
        self.tick(MONDAY)
        self.tick(MONDAY + datetime.timedelta(seconds=30))
        self.tick(MONDAY + datetime.timedelta(seconds=90))
        self.assertEqual(calls, [15])
        self.tick(MONDAY + datetime.timedelta(days=1))     # (the next day it runs again)
        self.assertEqual(calls, [15, 15])

    def test_a_pc_that_slept_through_it_does_not_start_it_late(self):
        calls = []
        self.m.sleep.start = calls.append
        self.put(self.entry("sleep:15"))
        self.tick(datetime.datetime(2026, 11, 30, 23, 5))
        self.assertEqual(calls, [])

    def test_with_no_light_on_it_says_so_and_does_not_fail(self):
        self.switch(False, *IDS)
        self.put(self.entry("sleep:30"))
        with self.assertLogs("glowstage.manager", logging.INFO) as logs:
            self.tick()
        self.assertFalse(self.m.sleep.active)
        self.assertTrue(any("nothing started" in line for line in logs.output), logs.output)
        self.assertFalse(any("failed" in line for line in logs.output), logs.output)

    def test_someones_home_skips_it(self):
        calls = []
        self.m.sleep.start = calls.append
        self.config.data["settings"]["presence"] = {"on": True}
        self.assertTrue(self.m.presence.active)
        self.put(self.entry("sleep:30"))
        self.tick()
        self.assertEqual(calls, [])


class SomeLights(Base):
    def test_pc_off_switches_only_the_pc_lights(self):
        self.put(self.entry("off", "pc"))
        self.tick()
        self.assertEqual(self.on(*IDS), {"fan": False, "ram": False, "lamp": True, "strip": True, "bed": True})

    def test_room_off_and_then_on_again(self):
        self.put(self.entry("off", "room"))
        self.tick()
        self.assertEqual(self.on("fan", "lamp", "strip"), {"fan": True, "lamp": False, "strip": False})
        self.put(self.entry("on", "room", time="23:30"))
        self.tick(datetime.datetime(2026, 11, 30, 23, 30, 5))
        self.assertEqual(self.on("fan", "lamp", "strip"), {"fan": True, "lamp": True, "strip": True})

    def test_a_group_switches_only_its_lights(self):
        self.m.create_group("Desk", ["fan", "lamp"])
        self.put(self.entry("off", "group:Desk"))
        self.tick()
        self.assertEqual(self.on(*IDS), {"fan": False, "ram": True, "lamp": False, "strip": True, "bed": True})

    def test_a_group_is_found_in_any_case(self):
        self.m.create_group("Desk", ["lamp"])
        self.put(self.entry("off", "group:desk"))
        self.tick()
        self.assertFalse(self.m.states["lamp"].on)

    def test_lights_you_leave_alone_stay_as_they_are(self):
        self.m.create_group("Desk", ["fan", "lamp"])
        self.m.set_locked("fan", True)
        self.m.set_locked("bed", True)
        for lights, gone in (("pc", ["ram"]), ("room", ["lamp", "strip"]), ("group:Desk", ["lamp"]), ("all", ["ram", "lamp", "strip"])):
            self.switch(True, *IDS)
            self.config.data["schedules"] = [self.entry("off", None if lights == "all" else lights)]
            self.fired.clear()
            self.tick()
            off = [i for i, v in self.on(*IDS).items() if not v]
            self.assertEqual(sorted(off), sorted(gone), lights)

    def test_a_group_of_only_locked_lights_does_nothing_and_does_not_fail(self):
        self.m.create_group("Bed", ["bed"])
        self.m.set_locked("bed", True)
        self.put(self.entry("off", "group:Bed"))
        with self.assertLogs("glowstage.manager", logging.INFO) as logs:
            self.tick()
        self.assertTrue(self.m.states["bed"].on)
        self.assertFalse(any("failed" in line for line in logs.output), logs.output)

    def test_an_old_entry_still_switches_every_light(self):
        self.put({"time": "23:00", "days": EVERY, "action": "off", "enabled": True})
        self.tick()
        self.assertFalse(any(self.on(*IDS).values()))

    def test_two_entries_at_the_same_time_for_different_lights_both_run(self):
        self.put(self.entry("off", "pc"), self.entry("off", "room"))
        self.tick()
        self.assertFalse(any(self.on(*IDS).values()))

    def test_it_runs_once_that_day(self):
        self.put(self.entry("off", "room"))
        self.tick()
        self.switch(True, "lamp")
        self.tick(MONDAY + datetime.timedelta(seconds=30))
        self.assertTrue(self.m.states["lamp"].on)

    def test_a_removed_group_logs_one_clear_line_and_switches_nothing(self):
        self.m.create_group("Desk", ["lamp"])
        self.put(self.entry("off", "group:Desk"))
        self.m.delete_group("Desk")
        with self.assertLogs("glowstage.manager", logging.INFO) as logs:
            self.tick()
        self.assertTrue(all(self.on(*IDS).values()))
        gone = [line for line in logs.output if "is gone" in line]
        self.assertEqual(len(gone), 1, logs.output)
        self.assertIn("Desk", gone[0])
        self.assertFalse(any("failed" in line for line in logs.output), logs.output)
        self.assertEqual(self.config.data["schedules"][0]["lights"], "group:Desk")     # (kept, for the window to show)

    def test_someones_home_skips_them(self):
        self.m.create_group("Desk", ["lamp"])
        self.config.data["settings"]["presence"] = {"on": True}
        self.assertTrue(self.m.presence.active)
        self.put(self.entry("off", "pc"), self.entry("off", "room"), self.entry("off", "group:Desk"))
        self.tick()
        self.assertTrue(all(self.on(*IDS).values()))


class Names(Base):
    name = staticmethod(DeviceManager.schedule_name)

    def test_the_log_reads_well(self):
        self.assertEqual(self.name(self.entry("sleep:30")), "23:00 fade off 30 min")
        self.assertEqual(self.name(self.entry("off", "room", time="23:30")), "23:30 room off")
        self.assertEqual(self.name(self.entry("on", "pc", time="07:00")), "07:00 PC on")
        self.assertEqual(self.name(self.entry("off", "group:Desk")), "23:00 Desk off")
        self.assertEqual(self.name({"time": "sunset", "offset": -30, "action": "sleep:15"}), "sunset-30 fade off 15 min")

    def test_old_names_stay(self):
        self.assertEqual(self.name(self.entry("off")), "23:00")
        self.assertEqual(self.name(self.entry("on", "all")), "23:00")
        self.assertEqual(self.name(self.entry("preset:Cozy")), "23:00")
        self.assertEqual(self.name({"time": "07:00", "action": "wake:30"}), "07:00 (wake-up from 06:30)")

    def test_the_change_is_logged_under_the_name(self):
        self.put(self.entry("off", "room", time="23:00"))
        with self.assertLogs("glowstage.manager", logging.INFO) as logs:
            self.tick()
        self.assertTrue(any("Schedule 23:00 room off: off" in line for line in logs.output), logs.output)


class Overview(Base):
    NOON = datetime.datetime(2026, 11, 30, 12, 0)

    def detail(self, *items):
        self.put(*items)
        got = [i for i in automatic_overview(self.m, self.NOON) if i["id"] == "schedules"]
        self.assertEqual(len(got), 1)
        return got[0]["detail"]

    def test_a_fade_off(self):
        self.assertEqual(self.detail(self.entry("sleep:30")), "1 schedule. Next: Fade off at 23:00.")

    def test_some_lights(self):
        self.m.config.data["groups"] = [{"name": "Desk", "ids": []}]     # (a time for a group that is gone isn't "Next")
        self.assertIn("Next: Room lights off at 23:30.", self.detail(self.entry("off", "room", time="23:30")))
        self.assertIn("Next: PC lights on at 23:30.", self.detail(self.entry("on", "pc", time="23:30")))
        self.assertIn("Next: Desk lights off at 23:30.", self.detail(self.entry("off", "group:Desk", time="23:30")))

    def test_the_old_words_stay(self):
        self.assertIn("Next: All off at 23:00.", self.detail(self.entry("off")))
        self.assertIn("Next: All on at 23:00.", self.detail(self.entry("on", "all")))
        self.assertIn("Next: Cozy at 23:00.", self.detail(self.entry("preset:Cozy")))

    def test_several_schedules_still_count(self):
        text = self.detail(self.entry("sleep:30"), self.entry("off", "room", time="23:30"))
        self.assertTrue(text.startswith("2 schedules. Next: Fade off at 23:00."), text)


class Window(unittest.TestCase):
    """The window's side, read from the source (the ui tests do the same): the choices, the second select,
    its accessible name, and the example of each new kind in the browser preview."""
    UI = Path(__file__).parent.parent / "glowstage" / "ui"

    def test_setup_offers_the_fade_choices_and_the_lights_select(self):
        js = (self.UI / "setup.js").read_text("utf-8")
        for minutes in (15, 30, 45, 60):
            self.assertIn(f'["sleep:{minutes}", "Fade off over {minutes} minutes"]', js)
        self.assertIn('"aria-label": "Which lights"', js)
        self.assertIn("(group removed)", js)
        self.assertIn('"aria-label": "What happens"', js)

    def test_the_preview_shows_each_new_kind(self):
        js = (self.UI / "mock.js").read_text("utf-8")
        self.assertIn('action: "sleep:30"', js)
        self.assertIn('lights: "room"', js)
        self.assertIn('lights: "group:Desk"', js)

    def test_the_row_still_wraps(self):
        css = (self.UI / "style.css").read_text("utf-8")
        self.assertIn(".sched-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }", css)
        self.assertIn(".sched-lights", css)


if __name__ == "__main__":
    unittest.main()
