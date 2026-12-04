"""Setup → Schedule, "Add a time": the button opens a small menu of quick picks (wake up on weekdays, lights off at midnight,
fade off at bedtime, warm light at sunset, lights off when leaving for work) and "Something else" (today's empty time). A pick is
added as one entry set_schedules takes, with presets that exist, and opens its editor at once (S.schedAdded); it is saved once.
The code is cut out of glowstage/ui/setup.js and run with Node (tests/schedule_picks_runner.js); nothing reads the clock."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "schedule_picks_runner.js"
EVERY = [0, 1, 2, 3, 4, 5, 6]
WEEK = [0, 1, 2, 3, 4]


def run(case, presets, schedules=()):
    case = {**case, "data": {"presets": presets, "schedules": list(schedules), "groups": []}}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def pick(i, presets, schedules=()):
    return run({"case": "pick", "pick": i}, presets, schedules)


WARM = [{"name": "Focus"}, {"name": "Warm white"}, {"name": "Late night"}]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheMenu(unittest.TestCase):
    def test_the_button_opens_five_picks_and_something_else(self):
        r = run({"case": "menu"}, WARM)
        self.assertEqual(r["button"], "Add a time")
        self.assertEqual(r["haspopup"], "menu")
        self.assertEqual([m["text"] for m in r["menu"]], [
            "Wake up at 7:00 on weekdays", "Lights off at midnight", "Fade off at bedtime", "Warm light at sunset",
            "Lights off when I leave for work", "Something else"])
        self.assertTrue(all(m["icon"] for m in r["menu"]))

    def test_the_button_says_another_when_there_are_times(self):
        r = run({"case": "menu"}, WARM, [{"time": "07:00", "days": EVERY, "action": "off", "enabled": True}])
        self.assertEqual(r["button"], "Add another time")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheEntries(unittest.TestCase):
    def entry(self, i, presets=WARM):
        r = pick(i, presets)
        self.assertEqual(r["call"], "set_schedules")
        self.assertEqual(r["calls"], 1)           # (saved once, through the same call as before)
        self.assertTrue(r["added"])               # (its editor opens at once)
        self.assertEqual(len(r["saved"]), 1)
        return r["saved"][0]

    def test_wake_up_on_weekdays_ends_in_the_warm_preset(self):
        self.assertEqual(self.entry(0), {"time": "07:00", "days": WEEK, "action": "wake:30", "then": "Warm white", "enabled": True})

    def test_wake_up_without_a_warm_preset_has_no_then(self):
        self.assertEqual(self.entry(0, [{"name": "Focus"}]), {"time": "07:00", "days": WEEK, "action": "wake:30", "enabled": True})
        self.assertEqual(self.entry(0, []), {"time": "07:00", "days": WEEK, "action": "wake:30", "enabled": True})

    def test_lights_off_at_midnight(self):
        self.assertEqual(self.entry(1), {"time": "00:00", "days": EVERY, "action": "off", "enabled": True})

    def test_fade_off_at_bedtime(self):
        self.assertEqual(self.entry(2), {"time": "23:00", "days": EVERY, "action": "sleep:30", "enabled": True})

    def test_warm_light_at_sunset_uses_the_warm_preset(self):
        self.assertEqual(self.entry(3), {"time": "sunset", "offset": 0, "days": EVERY, "action": "preset:Warm white", "enabled": True})

    def test_warm_light_at_sunset_without_one_is_lights_on(self):
        self.assertEqual(self.entry(3, [{"name": "Focus"}]), {"time": "sunset", "offset": 0, "days": EVERY, "action": "on", "enabled": True})
        self.assertEqual(self.entry(3, []), {"time": "sunset", "offset": 0, "days": EVERY, "action": "on", "enabled": True})

    def test_lights_off_when_leaving_for_work(self):
        self.assertEqual(self.entry(4), {"time": "08:30", "days": WEEK, "action": "off", "enabled": True})

    def test_something_else_is_todays_empty_time(self):
        self.assertEqual(self.entry(5), {"time": "23:00", "days": EVERY, "action": "preset:Late night", "enabled": True})
        self.assertEqual(self.entry(5, []), {"time": "23:00", "days": EVERY, "action": "off", "enabled": True})

    def test_a_pick_is_added_after_the_times_there_are(self):
        old = {"time": "06:00", "days": EVERY, "action": "on", "enabled": True}
        r = pick(1, WARM, [old])
        self.assertEqual([e["time"] for e in r["saved"]], ["06:00", "00:00"])


if __name__ == "__main__":
    unittest.main()
