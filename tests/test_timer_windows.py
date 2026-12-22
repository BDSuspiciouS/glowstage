"""Home → Timers: Focus timer, Countdown, Breathe and Sleep timer work the same way: open one, click a tile, it runs.
The windows are cut out of glowstage/ui/app.js and run with Node, with the page's own h() and folds and a clock the
test gives them (tests/timer_windows_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "timer_windows_runner.js"

PRESETS = {"presets": [{"name": "Focus"}, {"name": "Cozy"}]}
EVENING = [2026, 0, 10, 18, 0]


def run(fn, data=None, steps=(), now=EVENING, fail=()):
    case = {"fn": fn, "data": data or {}, "steps": list(steps), "now": now, "fail": list(fail)}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def names(shot):
    return [b["name"] for b in shot["buttons"]]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Tiles(unittest.TestCase):
    def test_the_sleep_tiles_say_when_and_start_at_once(self):
        first = run("openSleepTimer")[0]
        self.assertEqual(names(first)[:4], ["Sleep timer of 15 minutes, off at 18:15", "Sleep timer of 30 minutes, off at 18:30",
                                            "Sleep timer of 1 hour, off at 19:00", "Sleep timer of 1½ hours, off at 19:30"])
        self.assertTrue(names(first)[4].startswith("Other…"))
        self.assertEqual(first["focus"], names(first)[0])
        self.assertEqual((first["ok"], first["cancel"], first["calls"]), ("Close", False, []))
        for i, minutes in enumerate([15, 30, 60, 90]):
            after = run("openSleepTimer", steps=[{"click": names(first)[i]}])[-1]
            self.assertEqual(after["calls"], [["start_sleep_timer", minutes]])
            self.assertFalse(after["open"])

    def test_the_countdown_tiles_start_with_the_name_you_typed(self):
        first = run("openCountdown")[0]
        self.assertEqual(first["focus"], "countdown-label")
        self.assertEqual(names(first)[1], "Start a countdown of 5 minutes, done at 18:05")
        self.assertEqual(len(names(first)), 6)
        self.assertIn(["countdown-label", "Name"], first["labels"])
        for minutes in (3, 5, 10, 15, 30):
            after = run("openCountdown", steps=[{"type": ["countdown-label", "  Tea "]},
                                                {"click": f"Start a countdown of {minutes} minutes"}])[-1]
            self.assertEqual(after["calls"], [["start_countdown", minutes, "Tea"]])
            self.assertEqual(after["toasts"], [f"Countdown started: Tea, {minutes} minutes"])

    def test_enter_in_the_name_goes_to_the_tiles(self):
        after = run("openCountdown", steps=[{"type": ["countdown-label", "Tea"]}, {"enter": "countdown-label"}])[-1]
        self.assertEqual(after["focus"], "Start a countdown of 3 minutes, done at 18:03")
        self.assertEqual(after["calls"], [])

    def test_the_focus_tiles_start_with_the_work_light(self):
        first = run("openFocus", PRESETS)[0]
        self.assertEqual(names(first)[:3], ["Start a focus timer: 25 min work, 5 min break, 4 rounds · until 19:55",
                                            "Start a focus timer: 50 min work, 10 min break, 2 rounds · until 19:50",
                                            "Start a focus timer: 15 min work, 5 min break, 3 rounds · until 18:55"])
        self.assertEqual(first["focus"], names(first)[0])
        self.assertIn("Work light", first["text"])
        self.assertEqual(first["open_folds"], 0)
        for i, (work, rest, rounds) in enumerate([(25, 5, 4), (50, 10, 2), (15, 5, 3)]):
            after = run("openFocus", PRESETS, [{"click": names(first)[i]}])[-1]
            self.assertEqual(after["calls"], [["start_focus", work, rest, rounds, "Focus"]])
        after = run("openFocus", PRESETS, [{"type": ["focus-look", "Cozy"]}, {"click": names(first)[0]}])[-1]
        self.assertEqual(after["calls"], [["start_focus", 25, 5, 4, "Cozy"]])

    def test_what_you_used_last_is_a_tile_and_opens_your_own_times(self):
        data = dict(PRESETS, settings={"focus_last": {"work": 45, "rest": 15, "rounds": 3, "look": "Cozy"}})
        first, after = run("openFocus", data, [{"click": "Start a focus timer: Last time"}])
        self.assertEqual(first["open_folds"], 1)
        self.assertIn("Last time: 45 min work, 15 min break", first["text"])
        self.assertEqual(after["calls"], [["start_focus", 45, 15, 3, "Cozy"]])
        own = run("openFocus", data, [{"click": "Start a focus timer with your own times"}])[-1]
        self.assertEqual(own["calls"], [["start_focus", 45, 15, 3, "Cozy"]])
        same = run("openFocus", dict(PRESETS, settings={"focus_last": {"work": 50, "rest": 10, "rounds": 2, "look": ""}}))[0]
        self.assertNotIn("Last time", same["text"])
        self.assertEqual(same["open_folds"], 0)

    def test_a_breathing_pattern_starts_with_the_length_color_and_lights(self):
        first = run("openBreathe")[0]
        self.assertEqual(names(first)[:3], ["Start Calm breathing, in 4, out 6, for 3 minutes",
                                            "Start Box breathing, in 4, hold 4, out 4, hold 4, for 3 minutes",
                                            "Start 4-7-8 breathing, in 4, hold 7, out 8, for 3 minutes"])
        self.assertEqual(first["focus"], names(first)[0])
        self.assertIn("Color and lights: Teal blue, all lights", first["text"])
        self.assertEqual([b["checked"] for b in first["buttons"][3:]], ["false", "true", "false", "false"])
        for i, pattern in enumerate(["calm", "box", "478"]):
            after = run("openBreathe", steps=[{"click": names(first)[i]}])[-1]
            self.assertEqual(after["calls"], [["start_breathe", pattern, 3, "teal", ""]])
        steps = [{"click": "5 minutes"}, {"choose": ["breathe-color", "amber"]}, {"choose": ["breathe-place", "pc"]}, {"click": "Start Box"}]
        shots = run("openBreathe", steps=steps)
        self.assertIn("for 5 minutes", names(shots[1])[0])
        self.assertIn("Warm amber, PC lights", shots[3]["text"])
        self.assertEqual(shots[-1]["calls"], [["start_breathe", "box", 5, "amber", "pc"]])
        last = {"settings": {"breathe_last": {"pattern": "box", "minutes": 10, "color": "green", "group": "room"}}}
        shot = run("openBreathe", last, [{"click": "Start Calm"}])
        self.assertIn("Sage green, room lights", shot[0]["text"])
        self.assertEqual(shot[-1]["calls"], [["start_breathe", "calm", 10, "green", "room"]])

    def test_a_start_that_is_refused_says_why_and_keeps_the_window(self):
        after = run("openSleepTimer", steps=[{"click": "Sleep timer of 15 minutes"}], fail=["start_sleep_timer"])[-1]
        self.assertEqual((after["error"], after["open"], after["toasts"]), ("No luck", True, []))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OtherTime(unittest.TestCase):
    def check(self, fn, field, call, low, high):
        open_it = {"click": "Other…"}
        for value in ("0", str(high + 1), "2.5", ""):
            after = run(fn, steps=[open_it, {"type": [field, value]}, {"click": "Go"}])[-1]
            self.assertEqual(after["error"], f"Choose between {low} and {high} minutes", value)
            self.assertEqual((after["calls"], after["open"], after["focus"]), ([], True, field))
        opened = run(fn, steps=[open_it])[-1]
        self.assertIn([field, f"Minutes ({low} to {high})"], opened["labels"])
        self.assertEqual(opened["focus"], field)
        self.assertFalse(any(n.startswith("Other…") for n in names(opened)))      # (the field takes its place)
        for value, step in (("1", {"click": "Go"}), (str(high), {"enter": field})):
            after = run(fn, steps=[open_it, {"type": [field, value]}, step])[-1]
            self.assertEqual(after["calls"][0][:2], [call, int(value)])
            self.assertFalse(after["open"])

    def test_sleep(self):
        self.check("openSleepTimer", "sleep-minutes", "start_sleep_timer", 1, 240)

    def test_countdown(self):
        self.check("openCountdown", "countdown-minutes", "start_countdown", 1, 180)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Clock(unittest.TestCase):
    def test_times_across_midnight(self):
        late = [2026, 0, 10, 23, 50]
        self.assertEqual(names(run("openSleepTimer", now=late)[0])[0], "Sleep timer of 15 minutes, off at 00:05")
        self.assertIn("done at 00:20", names(run("openCountdown", now=late)[0])[4])
        self.assertIn("until 01:45", names(run("openFocus", PRESETS, now=late)[0])[0])

    def test_the_times_stay_right_and_the_refresh_stops_on_close(self):
        for fn, data in (("openSleepTimer", {}), ("openCountdown", {}), ("openFocus", PRESETS), ("openBreathe", {})):
            first, later, closed = run(fn, data, [{"minutes": 5}, {"close": True}])
            self.assertEqual(first["timers"], 1, fn)
            clockless = lambda name: re.sub(r"\d\d:\d\d", "", name)
            self.assertEqual(clockless(later["focus"]), clockless(first["focus"]), fn)
            if fn != "openBreathe":
                self.assertNotEqual(names(later)[0], names(first)[0], fn)
            self.assertEqual(closed["timers"], 0, fn)
        self.assertIn("off at 18:20", names(run("openSleepTimer", steps=[{"minutes": 5}])[-1])[0])


RUNNING = {
    "openSleepTimer": ({"sleep": {"until": 1768070000}}, "Stop the sleep timer", "cancel_sleep_timer", "Running: your lights switch off at"),
    "openFocus": (dict(PRESETS, focus={"label": "Focus · 18 min left", "work": 25, "rest": 5, "rounds": 4, "look": "Focus"}),
                  "Stop the focus timer", "stop_focus", "Running: Focus · 18 min left."),
    "openBreathe": ({"breathe": {"phase": "in", "pattern": "calm", "minutes": 3, "color": "teal", "group": "",
                                 "text": "Calm · breath 2 of 18 · 3 min left"}},
                    "Stop the breathing exercise", "stop_breathe", "Running: Calm · breath 2 of 18 · 3 min left."),
}
TWO = {"countdown": {"items": [{"id": 1, "name": "Tea", "state": "running", "clock": "4:30"},
                               {"id": 2, "name": "Pizza", "state": "running", "clock": "13:00"}]}}
THREE = {"countdown": {"items": TWO["countdown"]["items"] + [{"id": 3, "name": "Egg", "state": "ringing", "clock": "0:00"}]}}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Running(unittest.TestCase):
    def test_a_running_timer_says_so_and_stops_there(self):
        for fn, (data, stop, call, says) in RUNNING.items():
            first, after = run(fn, data, [{"click": stop}])
            self.assertTrue(first["text"].startswith(says), first["text"])
            self.assertEqual(after["calls"], [[call]], fn)
            self.assertNotIn("Running:", after["text"])
            self.assertTrue(after["open"])
            self.assertEqual(after["focus"], names(after)[0])
            failed = run(fn, data, [{"click": stop}], fail=[call])[-1]
            self.assertIn("Running:", failed["text"])

    def test_nothing_running_shows_no_stop(self):
        for fn in (*RUNNING, "openCountdown"):
            shot = run(fn, {"breathe": {"phase": "done", "pattern": ""}})[0]
            self.assertFalse([n for n in names(shot) if n.startswith("Stop")], fn)
            self.assertNotIn("Running:", shot["text"])

    def test_the_line_goes_when_the_timer_ends_by_itself(self):
        data = RUNNING["openSleepTimer"][0]
        after = run("openSleepTimer", data, [{"data": {"sleep": None}}, {"minutes": 1}])[-1]
        self.assertNotIn("Running:", after["text"])

    def test_the_countdowns_that_run_each_have_a_stop(self):
        first, after = run("openCountdown", TWO, [{"click": "Stop Tea"}])
        self.assertEqual(names(first)[:2], ["Stop Tea", "Stop Pizza"])
        self.assertIn("Tea 4:30 left", first["text"])
        self.assertEqual(after["calls"], [["stop_countdown", 1]])
        self.assertNotIn("Tea 4:30", after["text"])
        self.assertIn("Pizza", after["text"])

    def test_at_three_you_stop_one_first(self):
        first, after = run("openCountdown", THREE, [{"click": "Stop Pizza"}])
        self.assertTrue(first["open"])
        self.assertIn("3 countdowns are running already: stop one first.", first["text"])
        self.assertTrue(all(b["disabled"] for b in first["buttons"] if b["name"].startswith(("Start", "Other"))))
        self.assertEqual(first["focus"], "Stop Tea")
        self.assertIn("Done, Egg", names(first))
        self.assertFalse(any(b["disabled"] for b in after["buttons"]))
        self.assertNotIn("stop one first", after["text"])
        self.assertEqual(after["focus"], "Start a countdown of 3 minutes, done at 18:03")
        done = run("openCountdown", THREE, [{"click": "Done, Egg"}])[-1]
        self.assertEqual(done["calls"], [["done_countdown", 3]])

    def test_no_text_is_broken(self):
        cases = [(fn, data) for fn, (data, *_) in RUNNING.items()]
        cases += [("openCountdown", THREE), ("openSleepTimer", {}), ("openCountdown", {}), ("openFocus", {}), ("openBreathe", {})]
        for fn, data in cases:
            for shot in run(fn, data):
                for text in [shot["text"], *names(shot)]:
                    for bad in ("[object", "undefined", "NaN", "null"):
                        self.assertNotIn(bad, text, fn)


if __name__ == "__main__":
    unittest.main()
