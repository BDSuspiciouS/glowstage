"""Deleting a preset or a group says what else uses it, and a time or an automatic look that does nothing because of it says so
in Setup. The places are asked of a real manager (no real lights); the window's words are cut out of glowstage/ui/app.js and
run with Node (tests/uses_runner.js). Times and dates are fixed."""
import datetime
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import upcoming
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "uses_runner.js"
NOW = datetime.datetime(2026, 11, 30, 12, 0)        # (a Monday)
WEEK, WEEKDAYS = list(range(7)), [0, 1, 2, 3, 4]


class Light(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, f"Name {dev_id}")
        self.group, self.online = group, True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.m._register(Light("lamp"))
        self.m.save_preset("Evening")
        self.m.create_group("Desk", ["lamp"])
        self.s = self.m.config["settings"]

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def times(self, *items):
        self.m.config.data["schedules"] = [{"days": list(WEEK), "enabled": True, **i} for i in items]

    def preset(self, name="Evening"):
        return self.m.preset_uses(name, NOW)

    def group(self, name="Desk"):
        return self.m.group_uses(name, NOW)


class Preset(Base):
    def test_nothing_uses_it(self):
        self.assertEqual(self.preset(), {"uses": [], "after": ""})

    def test_times_in_words(self):
        action = "preset:Evening"
        self.times({"time": "07:00", "days": WEEKDAYS, "action": action}, {"time": "23:00", "action": action},
                   {"time": "09:00", "days": [5, 6], "action": action}, {"time": "10:00", "days": [0, 4], "action": action},
                   {"time": "sunset", "offset": -30, "action": action}, {"time": "sunrise", "action": action},
                   {"time": "08:00", "date": "03-14", "action": action}, {"time": "18:00", "date": "2026-12-24", "action": action})
        self.assertEqual(self.preset()["uses"], [
            "07:00 on weekdays", "23:00 every day", "09:00 at weekends", "10:00 on Mon and Fri", "30 min before sunset every day",
            "At sunrise every day", "08:00 on 14 Mar every year", "18:00 on 24 Dec 2026"])
        self.assertEqual(self.preset()["after"], "Those will do nothing without it.")

    def test_a_time_that_is_off_or_over_is_not_a_use(self):
        action = "preset:Evening"
        self.times({"time": "07:00", "action": action, "enabled": False}, {"time": "08:00", "date": "2026-01-02", "action": action},
                   {"time": "09:00", "date": "2026-12-01", "ran": "2026-12-01", "action": action})
        self.assertEqual(self.preset()["uses"], [])

    def test_the_automatic_looks(self):
        look = "preset:Evening"
        self.s.update(auto_game=look, auto_video=look, auto_call=look, auto_live=look, obs_scenes={"Just chatting": look})
        self.m.config.data["app_looks"] = [{"exe": "photoshop.exe", "name": "Photoshop", "action": look}]
        self.assertEqual(self.preset()["uses"], ["A game is full screen", "A video is full screen", "You're in a call", "Photoshop is open"])
        self.m.obs.settings["on"] = True
        self.assertEqual(self.preset()["uses"], ["A game is full screen", "A video is full screen", "You're in a call", "You're on air",
                                                 "Photoshop is open", "The OBS scene Just chatting"])

    def test_one_use_says_that_one(self):
        self.s["auto_game"] = "preset:Evening"
        self.assertEqual(self.preset(), {"uses": ["A game is full screen"], "after": "That will do nothing without it."})

    def test_what_goes_back_or_goes_with_it_says_so(self):
        self.times({"time": "07:00", "days": WEEKDAYS, "action": "wake:30", "then": "Evening"}, {"time": "23:00", "action": "preset:Evening"})
        self.s["focus_last"] = {"work": 25, "rest": 5, "rounds": 4, "look": "Evening"}
        self.s["hotkeys"] = True
        self.s["hotkey_keys"] = {"preset:Evening": "Ctrl+Alt+Shift+E"}
        self.m.config.data["nanoleaf_touch"] = {"panels": {"on": True, "actions": {"double": "preset:Evening"}}}
        got = self.preset()
        self.assertEqual(got["uses"], ["23:00 every day", "The wake-up at 07:00 on weekdays", "The focus timer", "Ctrl+Alt+Shift+E",
                                       "A double tap on a Nanoleaf"])
        self.assertEqual(got["after"], "A wake-up that ends on it will end in warm white. The focus timer goes back to Keep my lights. "
                         "Its hotkey goes with it. Its Nanoleaf touch goes back to Nothing. The rest will do nothing without it.")

    def test_a_hotkey_that_is_switched_off_is_not_a_use(self):
        self.s["hotkeys"] = False
        self.s["hotkey_keys"] = {"preset:Evening": "Ctrl+Alt+Shift+E"}
        self.assertEqual(self.preset()["uses"], [])

    def test_presets_in_turn_goes_on_or_stops(self):
        self.m.cycle.names = ["Evening", "Cozy", "Reading"]
        self.assertEqual(self.preset(), {"uses": ["Presets in turn"], "after": "Presets in turn will go on without it."})
        self.m.cycle.names = ["Evening", "Cozy"]
        self.assertEqual(self.preset()["after"], "Presets in turn will stop.")
        self.m.cycle.names = []

    def test_asking_changes_nothing_and_is_reachable_from_the_window(self):
        self.times({"time": "23:00", "action": "preset:Evening"})
        before = json.dumps(self.m.config.data, sort_keys=True)
        api = Api(SimpleNamespace(manager=self.m, config=self.m.config))
        self.assertEqual(api.preset_uses("Evening")["result"]["uses"], ["23:00 every day"])
        self.assertEqual(api.group_uses("Desk")["result"], {"uses": [], "after": ""})
        self.assertEqual(json.dumps(self.m.config.data, sort_keys=True), before)


class Group(Base):
    def test_times_for_the_group(self):
        self.times({"time": "07:30", "days": WEEKDAYS, "action": "on", "lights": "group:desk"}, {"time": "08:00", "action": "off", "lights": "room"})
        self.assertEqual(self.group(), {"uses": ["07:30 on weekdays"], "after": "That will do nothing without it."})

    def test_what_uses_all_lights_instead(self):
        self.s.update(attention=True, attention_lights="group:Desk", sound_alerts={"on": True, "lights": "group:Desk"},
                      break_reminders={"look": {"on": True, "every": 20}, "lights": "group:Desk"},
                      clap={"on": True, "lights": "group:Desk"}, breathe_last={"group": "Desk"})
        got = self.group()
        self.assertEqual(got["uses"], ["A program wants your attention", "Doorbell and other sounds", "Break reminders",
                                       "The breathing exercise", "Clap twice"])
        self.assertEqual(got["after"], "A program wants your attention, Doorbell and other sounds, Break reminders and "
                         "The breathing exercise will use all lights instead. Clap twice will switch the room's lights instead.")

    def test_what_is_switched_off_is_not_a_use(self):
        self.s.update(attention=False, attention_lights="group:Desk", sound_alerts={"on": False, "lights": "group:Desk"},
                      break_reminders={"look": {"on": False, "every": 20}, "lights": "group:Desk"}, clap={"on": False, "lights": "group:Desk"},
                      presence={"on": False, "lights": "groups", "groups": ["Desk"]})
        self.assertEqual(self.group()["uses"], [])

    def test_while_youre_away(self):
        self.s["presence"] = {"on": True, "lights": "groups", "groups": ["Desk"]}
        self.assertEqual(self.group()["after"], "While you're away will have no lights to play with.")
        self.m.create_group("Bed", ["lamp"])
        self.s["presence"] = {"on": True, "lights": "groups", "groups": ["Desk", "Bed"]}
        self.assertEqual(self.group()["after"], "While you're away will go on with your other groups.")

    def test_a_group_that_isnt_there(self):
        self.assertEqual(self.group("Nope"), {"uses": [], "after": ""})


class DoesNothing(Base):
    def test_which_entries_do_nothing(self):
        ask = self.m.schedule_does_nothing
        self.assertEqual(ask({"action": "preset:Gone"}), "preset")
        self.assertEqual(ask({"action": "on", "lights": "group:Gone"}), "group")
        for fine in ({"action": "preset:Evening"}, {"action": "off", "lights": "group:desk"}, {"action": "on"},
                     {"action": "wake:30", "then": "Gone"}, {"action": "sleep:30"}, {"action": "show"}):
            self.assertEqual(ask(fine), "", fine)

    def test_coming_up_and_next_leave_them_out(self):
        self.times({"time": "13:00", "action": "preset:Gone"}, {"time": "14:00", "action": "on", "lights": "group:Gone"},
                   {"time": "15:00", "action": "wake:15", "then": "Gone"})
        self.assertEqual([i["what"] for i in upcoming.upcoming(self.m, NOW)], ["Wake-up light, ready at 15:00"])
        (line,) = [i for i in automatic_overview(self.m, NOW) if i["id"] == "schedules"]
        self.assertIn("Next: Wake-up at 15:00.", line["detail"])

    def test_an_app_that_lost_its_preset_does_not_stop_you_changing_another(self):
        self.m.config.data["app_looks"] = [{"exe": "a.exe", "name": "A", "action": "preset:Gone"},
                                           {"exe": "b.exe", "name": "B", "action": "preset:Gone too"}]
        self.m.set_app_looks([{"exe": "a.exe", "name": "A", "action": "preset:Evening"},
                              {"exe": "b.exe", "name": "B", "action": "preset:Gone too"}])
        self.assertEqual([a["action"] for a in self.m.config.data["app_looks"]], ["preset:Evening", "preset:Gone too"])
        with self.assertRaises(ValueError):
            self.m.set_app_looks([{"exe": "c.exe", "action": "preset:Never was"}])


def run(**case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True, encoding="utf-8",
                         check=True, cwd=ROOT).stdout
    for bad in ("[object", "undefined", "NaN"):
        assert bad not in out.replace('"need": null', ""), out
    return json.loads(out)


def time_(**more):
    return {"time": "07:30", "days": WEEK, "action": "on", "enabled": True, **more}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class DeleteWindow(unittest.TestCase):
    def test_nothing_extra_when_nothing_uses_it(self):
        got = run(uses={"uses": [], "after": ""})
        self.assertEqual((got["words"], got["margin"], got["asked"]), ("", "", [["preset_uses", "Cozy"]]))

    def test_the_line_comes_after_the_window_and_the_card_grows_upward(self):
        got = run(uses={"uses": ["07:00 on weekdays", "A game is full screen"], "after": "Those will do nothing without it."})
        self.assertEqual(got["before"], "")
        self.assertEqual(got["words"], "Also used by: 07:00 on weekdays, A game is full screen. Those will do nothing without it.")
        self.assertEqual((got["margin"], got["after"]), ("60px", ""))       # (grown 60: that much below; gone when it closes)

    def test_never_more_room_than_there_is_above(self):
        self.assertEqual(run(uses={"uses": ["A"], "after": "x"}, top=20)["margin"], "24px")

    def test_four_and_then_how_many_more(self):
        got = run(uses={"uses": ["a", "b", "c", "d", "e", "f", "g"], "after": "Those will do nothing without it."})
        self.assertTrue(got["words"].startswith("Also used by: a, b, c, d and 3 more. "), got["words"])

    def test_phrases_with_commas_are_kept_apart(self):
        got = run(uses={"uses": ["07:00 on Mon, Wed and Fri", "A game is full screen"], "after": "x"})
        self.assertIn("07:00 on Mon, Wed and Fri; A game is full screen.", got["words"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class SetupNeeds(unittest.TestCase):
    DATA = {"presets": [{"name": "Cozy"}], "groups": [{"name": "Desk"}]}

    def need(self, controls=None, **data):
        return run(data={**self.DATA, **data}, controls=controls or [])

    def test_one_broken_time_lands_on_its_choice(self):
        got = self.need(schedules=[time_(), time_(lights="group:Bed")])
        self.assertEqual(got["need"], {"text": "The time 07:30 uses a group you removed",
                                       "tabs": {"schedule": "The time 07:30 uses a group you removed"}})
        self.assertEqual(got["tabs"], ["schedule"])
        self.assertEqual(got["landed"], ['.sched-row[data-i="1"] .sched-lights'])
        got = self.need(schedules=[time_(time="sunset", action="preset:Gone")])
        self.assertEqual(got["need"]["text"], "The sunset time uses a preset you removed")
        self.assertEqual(got["landed"], ['.sched-row[data-i="0"] .sched-action'])

    def test_two_are_counted(self):
        got = self.need(schedules=[time_(action="preset:Gone"), time_(lights="group:Bed")])
        self.assertEqual(got["need"]["text"], "2 times in your schedule do nothing")

    def test_what_still_works_or_is_off_or_over_is_no_problem(self):
        got = self.need(schedules=[time_(enabled=False, action="preset:Gone"), time_(date="2020-01-01", action="preset:Gone"),
                                   time_(date="2999-01-01", ran="2999-01-01", action="preset:Gone"),
                                   time_(action="wake:30", then="Gone"), time_(lights="group:desk"), time_(action="preset:Cozy")],
                        settings={"auto_live": "preset:Gone", "obs_scenes": {"A": "preset:Gone"}}, obs={"on": False})
        self.assertIsNone(got["need"])

    def test_pairing_comes_first_and_the_head_names_both(self):
        got = self.need(controls=["Pair Floor lamp"], devices=[{"name": "Floor lamp", "paired": False}], schedules=[time_(action="preset:Gone")])
        self.assertEqual(got["need"]["text"], "Floor lamp needs pairing and 1 time does nothing")
        self.assertEqual(sorted(got["need"]["tabs"]), ["lights", "schedule"])
        self.assertEqual(got["tabs"], ["lights"])

    def test_an_automatic_look(self):
        got = self.need(settings={"auto_game": "preset:Gone"})
        self.assertEqual(got["need"]["tabs"], {"automatic": "“A game is full screen” uses a preset you removed"})
        self.assertEqual(got["landed"], ['[data-find="auto_game"] select'])
        got = self.need(controls=["Look while Paint is open"], appLooks=[{"name": "Paint", "action": "preset:Gone"}],
                        settings={"auto_call": "preset:Gone"})
        self.assertEqual(got["need"]["text"], "2 automatic looks do nothing")

    def test_away_with_every_group_gone(self):
        got = self.need(presence={"on": True, "lights": "groups", "groups": ["Bed"]})
        self.assertEqual(got["need"]["text"], "While you're away uses only groups you removed")
        self.assertEqual(got["landed"], [".away-part select"])
        self.assertIsNone(self.need(presence={"on": True, "lights": "groups", "groups": ["Bed", "Desk"]})["need"])


class Window(unittest.TestCase):
    UI = ROOT / "glowstage" / "ui"

    def test_both_delete_windows_ask(self):
        self.assertIn('usedByLine("preset_uses", name)', (self.UI / "app.js").read_text(encoding="utf-8"))
        self.assertIn('usedByLine("group_uses", name)', (self.UI / "setup.js").read_text(encoding="utf-8"))

    def test_the_dot_in_front_of_a_time(self):
        setup = (self.UI / "setup.js").read_text(encoding="utf-8")
        self.assertIn('doesNothing(s) ? h("i", { class: "dev-dot is-warn sched-dot", "aria-hidden": "true" })', setup)


if __name__ == "__main__":
    unittest.main()
