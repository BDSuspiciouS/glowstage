"""Each sound shows on its own lights (sound_alerts.py): a kind can use "Same as the others" (the general choice,
the default) or lights of its own. The model and the microphone are never used: a test calls the alert path
directly, and the lights' pulse (attention.notify) is a recorder."""

import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from glowstage import attention
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.sound_alerts import KINDS, SoundAlerts, clean_kind_lights, clean_settings, kind_settings, stored

UI = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
MOCK = (UI / "mock.js").read_text(encoding="utf-8")


class Cleaning(unittest.TestCase):
    ids = {"a": 1, "b": 2}

    def test_an_old_config_has_no_lights_of_its_own(self):
        old = {"on": True, "mic": "default", "lights": "group:Desk",
               "kinds": {"doorbell": {"on": True, "color": "#ffb000"}, "dog": {"on": False}}}
        got = stored(old)
        self.assertTrue(all("lights" not in one for one in got["kinds"].values()))
        self.assertEqual(kind_settings({"dog": {"on": True, "color": "#2d9cff"}})["dog"], {"on": True, "color": "#2d9cff"})
        self.assertEqual(got["lights"], "group:Desk")

    def test_the_values_are_the_general_ones_and_all(self):
        for value, want in (("", ""), (None, ""), ("  ", ""), ("all", "all"), ("light:b", "light:b"), ("group:desk", "group:Desk")):
            with self.subTest(value=value):
                self.assertEqual(clean_kind_lights(value, ["Desk"], self.ids), want)

    def test_a_kind_gets_its_own_lights_and_loses_them_again(self):
        got = clean_settings({"kinds": {"doorbell": {"lights": "group:Hall"}, "alarm": {"lights": "all"}}}, {}, ["Hall"], self.ids)
        self.assertEqual(got["kinds"]["doorbell"]["lights"], "group:Hall")
        self.assertEqual(got["kinds"]["alarm"]["lights"], "all")
        self.assertNotIn("lights", got["kinds"]["baby"])
        again = clean_settings({"kinds": {"doorbell": {"on": False}}}, got, ["Hall"], self.ids)      # (another change keeps it)
        self.assertEqual(again["kinds"]["doorbell"]["lights"], "group:Hall")
        same = clean_settings({"kinds": {"doorbell": {"lights": ""}}}, again, ["Hall"], self.ids)
        self.assertNotIn("lights", same["kinds"]["doorbell"])
        self.assertEqual(same["lights"], "")

    def test_the_general_choice_is_not_touched_by_a_kinds_own(self):
        got = clean_settings({"lights": "light:a", "kinds": {"dog": {"lights": "light:b"}}}, {}, [], self.ids)
        self.assertEqual((got["lights"], got["kinds"]["dog"]["lights"]), ("light:a", "light:b"))

    def test_bad_values_are_refused(self):
        for bad in ("light:z", "group:Bed", "nonsense", 5, ["all"], {"a": 1}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    clean_settings({"kinds": {"dog": {"lights": bad}}}, {}, ["Desk"], self.ids)

    def test_a_damaged_saved_value_is_left_out(self):
        got = kind_settings({"dog": {"on": True, "lights": 5}, "baby": {"lights": ""}})
        self.assertNotIn("lights", got["dog"])
        self.assertNotIn("lights", got["baby"])


class Routing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.calls = []
        self.m.attention = NS(notify=lambda color, ids=None, rounds=1: self.calls.append((color, ids, rounds)) or 2)
        self.groups = [{"name": "Hall"}, {"name": "Bedroom"}]
        self.m.my_groups = lambda: self.groups
        self.m.group_lights = lambda name: {"Hall": ["h1"], "Bedroom": ["b1", "b2"]}.get(name, [])
        self.m.devices["lamp"] = object()
        self.alerts = SoundAlerts(self.m, scorer=lambda: None, opener=lambda source: None)

    def tearDown(self):
        self.alerts.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, lights="", **own):
        self.m.config["settings"]["sound_alerts"] = {
            "on": True, "mic": "default", "lights": lights, "kinds": {k: {"lights": v} for k, v in own.items()}}

    def test_a_light_that_is_hidden_is_gone_for_a_kind_and_for_the_general_choice(self):
        self.settings(lights="", dog="light:lamp")
        self.assertEqual(self.alerts.kind_pick("dog"), ("light:lamp", False))
        self.m.config.data["hidden"] = ["lamp"]          # (hidden: the window doesn't offer it, so it must not flash either)
        self.assertEqual(self.alerts.kind_pick("dog"), ("", True))
        self.assertEqual(self.alerts._own_lights("dog"), {"lights": "", "lightsGone": True})
        self.alerts.alert("dog")
        self.assertIsNone(self.calls[-1][1])
        self.settings(lights="light:lamp")
        self.assertEqual(self.alerts.pick(), "")
        self.assertIsNone(self.alerts.lights())

    def test_without_lights_of_their_own_every_kind_uses_the_general_choice(self):
        self.settings(lights="group:Bedroom")
        for kind in KINDS:
            self.alerts.alert(kind.key)
        self.assertEqual({ids and tuple(ids) for _, ids, _ in self.calls}, {("b1", "b2")})
        self.assertEqual(len(self.calls), len(KINDS))
        self.calls.clear()
        self.settings()
        self.alerts.alert("dog")
        self.assertEqual(self.calls, [("#2d9cff", None, 2)])

    def test_a_kind_with_its_own_lights_pulses_only_those(self):
        self.settings(lights="group:Bedroom", doorbell="group:Hall", knock="light:lamp", alarm="all")
        for key in ("doorbell", "knock", "alarm", "baby"):
            self.alerts.alert(key)
        self.assertEqual([(c, ids) for c, ids, _ in self.calls],
                         [("#ffb000", ["h1"]), ("#ff8c00", ["lamp"]), ("#ff2a2a", None), ("#ff8fc0", ["b1", "b2"])])
        self.assertEqual(self.calls[2][2], 5)         # (and the kind's own rounds)

    def test_all_lights_for_a_kind_beats_a_general_group(self):
        self.settings(lights="light:lamp", alarm="all")
        self.assertIsNone(self.alerts.lights("alarm"))
        self.assertEqual(self.alerts.lights("dog"), ["lamp"])
        self.assertEqual(self.alerts.lights(), ["lamp"])

    def test_the_test_button_uses_the_kinds_lights_too(self):
        self.settings(doorbell="group:Hall")
        self.alerts.test("doorbell")
        self.alerts.test("knock")
        self.assertEqual([ids for _, ids, _ in self.calls], [["h1"], None])

    def test_a_removed_group_falls_back_to_the_general_choice(self):
        self.settings(lights="light:lamp", doorbell="group:Hall", baby="group:Bedroom")
        self.groups[:] = [{"name": "Bedroom"}]
        self.assertEqual(self.alerts.lights("doorbell"), ["lamp"])
        self.assertEqual(self.alerts.lights("baby"), ["b1", "b2"])
        self.alerts.alert("doorbell")
        self.assertEqual(self.calls[-1][1], ["lamp"])
        row = {k["key"]: k for k in self.alerts.describe()["kinds"]}
        self.assertEqual((row["doorbell"]["lights"], row["doorbell"]["lightsGone"]), ("", True))
        self.assertEqual((row["baby"]["lights"], row["baby"]["lightsGone"]), ("group:Bedroom", False))
        self.assertEqual((row["dog"].get("lights", ""), row["dog"].get("lightsGone", False)), ("", False))

    def test_a_removed_light_falls_back_to_every_light_when_the_general_choice_is_all(self):
        self.settings(knock="light:gone")
        self.assertIsNone(self.alerts.lights("knock"))
        self.assertTrue(self.alerts.describe()["kinds"][4]["lightsGone"])
        self.assertNotIn("lightsGone", self.alerts.describe()["kinds"][0])

    def test_the_fallback_is_checked_each_time_so_it_comes_back_with_the_group(self):
        self.settings(doorbell="group:Hall")
        self.groups[:] = []
        self.assertTrue(self.alerts.kind_pick("doorbell")[1])
        self.groups[:] = [{"name": "Hall"}]
        self.assertEqual(self.alerts.kind_pick("doorbell"), ("group:Hall", False))

    def test_the_phone_remote_and_the_general_describe_are_unchanged(self):
        self.settings(lights="group:Hall", baby="all")
        d = self.alerts.describe()
        self.assertEqual(d["lights"], "group:Hall")
        self.assertEqual(self.alerts.last, None)
        self.alerts.alert("baby")
        self.assertEqual(self.alerts.last[0], "baby")

    def test_renaming_a_group_moves_a_kinds_own_lights(self):
        self.settings(doorbell="group:Hall", baby="all")
        self.m._rename_in_settings("Hall", "Corridor")
        kinds = self.m.config["settings"]["sound_alerts"]["kinds"]
        self.assertEqual(kinds["doorbell"]["lights"], "group:Corridor")
        self.assertEqual(kinds["baby"]["lights"], "all")


class History(unittest.TestCase):
    """"Why did my lights change?" names the sound, on whichever lights it shows."""

    def test_the_entry_names_the_sound_and_the_source_is_the_same(self):
        seen = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        m = DeviceManager(Config(Path(tmp.name) / "config.json"))
        self.addCleanup(lambda: m._stop.set())

        def notify(color, ids=None, rounds=1):
            seen.append((getattr(attention._telling, "why", ""), getattr(attention._telling, "by", ""), ids))
            return 1
        m.attention = NS(notify=notify)
        m.my_groups = lambda: [{"name": "Hall"}]
        m.group_lights = lambda name: ["h1"]
        m.config["settings"]["sound_alerts"] = {"on": True, "kinds": {"doorbell": {"lights": "group:Hall"}}}
        alerts = SoundAlerts(m, scorer=lambda: None, opener=lambda source: None)
        self.addCleanup(alerts.stop)
        alerts.alert("doorbell")
        alerts.alert("dog")
        self.assertEqual(seen, [("Sound alert: Doorbell", "Sound alerts", ["h1"]), ("Sound alert: Dog barking", "Sound alerts", None)])


class Window(unittest.TestCase):
    def test_every_row_has_a_lights_select_with_a_name_and_the_options(self):
        self.assertIn('"aria-label": `Lights for ${k.label.toLowerCase()}`', SETUP)
        self.assertIn('save({ kinds: { [k.key]: { lights: e.target.value } } })', SETUP)
        for label in ("Lights: same as the others", "Lights: all lights", '"Lights: group " + g', '"Lights: " + name'):
            self.assertIn(label, SETUP)
        self.assertRegex(SETUP, r'\["", "Lights: same as the others"\], \["all", "Lights: all lights"\]')

    def test_a_removed_choice_shows_as_the_same_as_the_others_and_says_so(self):
        self.assertIn("k.lightsGone", SETUP)
        self.assertIn("were removed, so it uses the same as the others.", SETUP)

    def test_the_row_wraps_at_narrow_widths(self):
        row = re.search(r'class: "toggle-row sound-kind", style: "([^"]+)"', SETUP)
        self.assertIsNotNone(row)
        self.assertIn("flex-wrap:wrap", row.group(1))

    def test_the_mock_shows_one_kind_with_its_own_lights(self):
        self.assertIn('lights: key === "doorbell" ? "group:Hallway"', MOCK)
        self.assertIn("lightsGone", MOCK)
        self.assertIn('groups: ["Hallway", "Bedroom"]', MOCK)



if __name__ == "__main__":
    unittest.main()
