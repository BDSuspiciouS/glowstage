"""The presets you made or changed are a group of their own, first, on the Presets page and in every dropdown that lists
presets; then come Lighting and Moves to the music, each in the order of your list. The helpers are cut out of glowstage/ui/setup.js and run with Node
(tests/preset_groups_runner.js); the Schedule selects come from tests/schedule_rows_runner.js, the page from
tests/preset_filter_runner.js and moving a preset from tests/preset_move_runner.js. Nothing here reads the clock."""

import copy
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from glowstage.config import DEFAULT_PRESETS, OLD_PRESETS, Config, preset_is_yours
from glowstage.manager import DeviceManager
from tests.test_presets import FakeLight

ROOT = Path(__file__).parent.parent
SETUP = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
PRESETS = [
    {"name": "Focus", "effects": ["static"]},
    {"name": "Beat", "effects": ["music_pulse"]},
    {"name": "Movie", "effects": []},
    {"name": "Bars", "effects": ["music_bars"]},
]
OWN = [PRESETS[0], {"name": "My desk", "effects": [], "yours": True}, PRESETS[1], PRESETS[2],
       {"name": "My beat", "effects": ["music_pulse"], "yours": True}, PRESETS[3]]


def node(runner, case):
    out = subprocess.run(["node", str(Path(__file__).parent / runner)], input=json.dumps(case), capture_output=True,
                         text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out.strip().splitlines()[-1])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheHelpers(unittest.TestCase):
    def test_the_own_choices_come_first_then_the_two_groups_in_the_order_of_the_presets_page(self):
        nodes = node("preset_groups_runner.js", {"presets": PRESETS, "chosen": "preset:Beat"})["nodes"]
        self.assertEqual(nodes[:2], [["", "Nothing", False], ["screen", "Follow the screen", False]])
        self.assertEqual(nodes[2], {"group": "Lighting", "options": [["preset:Focus", "Focus", False], ["preset:Movie", "Movie", False]]})
        self.assertEqual(nodes[3], {"group": "Moves to the music", "options": [["preset:Beat", "Beat", True], ["preset:Bars", "Bars", False]]})
        self.assertEqual(len(nodes), 4)

    def test_the_chosen_value_is_selected_inside_a_group_and_among_the_own_choices(self):
        nodes = node("preset_groups_runner.js", {"presets": PRESETS, "chosen": "preset:Focus"})["nodes"]
        self.assertTrue(nodes[2]["options"][0][2])
        nodes = node("preset_groups_runner.js", {"presets": PRESETS, "chosen": ""})["nodes"]
        self.assertTrue(nodes[0][2])

    def test_an_empty_group_is_left_out(self):
        only_music = node("preset_groups_runner.js", {"presets": [PRESETS[1]], "chosen": ""})["nodes"]
        self.assertEqual([n["group"] for n in only_music[2:]], ["Moves to the music"])
        only_light = node("preset_groups_runner.js", {"presets": [PRESETS[0]], "chosen": ""})["nodes"]
        self.assertEqual([n["group"] for n in only_light[2:]], ["Lighting"])
        none = node("preset_groups_runner.js", {"presets": [], "chosen": ""})["nodes"]
        self.assertEqual(len(none), 2)

    def test_the_values_and_texts_can_be_set_and_the_flat_list_keeps_every_value(self):
        out = node("preset_groups_runner.js", {"presets": PRESETS, "chosen": "", "link": True})
        self.assertEqual([v for v, _ in out["flat"]], ["", "screen", "preset/Focus", "preset/Movie", "preset/Beat", "preset/Bars"])
        self.assertEqual(out["flat"][2], ["preset/Focus", "Preset: Focus"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheScheduleSelects(unittest.TestCase):
    def selects(self, entry):
        data = {"schedules": [entry], "presets": PRESETS, "sun": {"sunrise": "08:18", "sunset": "16:31"}, "groups": []}
        return {s["cls"]: s["items"] for s in node("schedule_rows_runner.js", {"case": "selects", "data": data})}

    def test_what_happens_has_its_choices_then_the_groups(self):
        items = self.selects({"time": "23:00", "days": [0, 1, 2, 3, 4, 5, 6], "action": "preset:Beat", "enabled": True})["sched-action"]
        self.assertEqual([i[0] for i in items[:-2]], ["off", "on", "wake:15", "wake:30", "wake:45", "sleep:15", "sleep:30", "sleep:45",
                                                       "sleep:60", "show"])
        self.assertEqual([i["group"] for i in items[-2:]], ["Lighting", "Moves to the music"])
        self.assertEqual([o[0] for o in items[-1]["options"]], ["preset:Beat", "preset:Bars"])
        self.assertEqual([o[0] for o in items[-1]["options"] if o[2]], ["preset:Beat"])

    def test_the_then_select_of_a_wake_up_has_nothing_first_and_keeps_a_removed_preset(self):
        sel = self.selects({"time": "07:00", "days": [0], "action": "wake:30", "then": "Gone", "enabled": True})["sched-then"]
        self.assertEqual(sel[0], ["", "Then: Nothing", False])
        self.assertEqual([i["group"] for i in sel[1:3]], ["Lighting", "Moves to the music"])
        self.assertEqual(sel[3], ["Gone", "Then: Gone (preset removed)", True])


class WhichAreYours(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True, "color": "#112233"})

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def yours(self):
        return [p["name"] for p in self.m.preset_previews() if p["yours"]]

    def test_none_of_the_shipped_ones_on_a_fresh_start(self):
        self.assertEqual(self.yours(), [])

    def test_a_shipped_one_in_the_form_an_older_version_had_is_not_yours(self):
        for old in OLD_PRESETS.values():
            self.assertFalse(preset_is_yours(copy.deepcopy(old)), old["name"])

    def test_no_shipped_preset_holds_its_lights_one_by_one(self):
        # (that is what tells a changed one from a shipped one)
        for p in [*DEFAULT_PRESETS, *OLD_PRESETS.values()]:
            self.assertNotIn("states", p, p["name"])

    def test_a_new_name_is_yours(self):
        self.m.save_preset("Mine")
        self.assertEqual(self.yours(), ["Mine"])

    def test_a_shipped_one_you_saved_over_is_yours(self):
        self.m.save_preset("Cozy")
        self.assertEqual(self.yours(), ["Cozy"])

    def test_a_shipped_one_removed_and_made_again_is_yours(self):
        self.m.delete_preset("Chill")
        self.assertEqual(self.yours(), [])
        self.m.save_preset("Chill")
        self.assertEqual(self.yours(), ["Chill"])

    def test_a_renamed_one_and_a_copy_are_yours(self):
        self.m.rename_preset("Focus", "Deep work")
        self.m.duplicate_preset("Reading")
        self.assertEqual(self.yours(), ["Deep work", "Reading copy"])

    def test_one_put_in_the_settings_file_stays_with_its_kind(self):
        # (no button in the app makes one like this: a look for all lights that no built-in preset has)
        added = {"name": "Velvet", "all": {"on": True, "brightness": 41, "mode": "color", "color": "#5a0f3c"}}
        self.assertFalse(preset_is_yours(added))
        self.m.config.data["presets"] = [*self.m.config["presets"], added]
        self.assertEqual(self.yours(), [])
        self.m.save_preset("Velvet")                 # (saved over with your lights: now it is)
        self.assertEqual(self.yours(), ["Velvet"])

    def test_asking_changes_nothing_in_the_settings_file(self):
        before = copy.deepcopy(self.m.config["presets"])
        self.m.preset_previews()
        self.assertEqual(self.m.config["presets"], before)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OnThePage(unittest.TestCase):
    def page(self, presets, steps=({"draw": True},)):
        return node("preset_filter_runner.js", {"presets": presets, "steps": list(steps)})

    def test_yours_first_then_lighting_then_music_and_each_preset_once(self):
        state = self.page(OWN)[-1]
        self.assertEqual(state["groups"], ["Yours", "Lighting", "Moves to the music"])
        self.assertEqual(state["cards"], ["My desk", "My beat", "Focus", "Movie", "Beat", "Bars"])

    def test_without_own_presets_there_is_no_yours_heading(self):
        state = self.page(PRESETS)[-1]
        self.assertEqual(state["groups"], ["Lighting", "Moves to the music"])

    def test_filtering_keeps_the_groups(self):
        many = OWN + [{"name": f"Extra {i}", "effects": []} for i in range(6)]
        state = self.page(many, [{"type": "my"}])[-1]
        self.assertEqual((state["groups"], state["cards"]), (["Yours"], ["My desk", "My beat"]))
        state = self.page(many, [{"type": "b"}])[-1]
        self.assertEqual((state["groups"], state["cards"]), (["Yours", "Moves to the music"], ["My beat", "Beat", "Bars"]))

    def test_the_dropdowns_list_yours_first_with_the_same_values(self):
        out = node("preset_groups_runner.js", {"presets": OWN, "chosen": "preset:My beat"})
        self.assertEqual([n["group"] for n in out["nodes"][2:]], ["Yours", "Lighting", "Moves to the music"])
        self.assertEqual(out["nodes"][2]["options"], [["preset:My desk", "My desk", False], ["preset:My beat", "My beat", True]])
        self.assertEqual(sorted(v for v, _ in out["flat"][2:]), sorted("preset:" + p["name"] for p in OWN))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class MovingInYours(unittest.TestCase):
    """The saved order has other presets between your own: what you see in Yours must still be what you get."""
    LIST = [{"name": "A", "yours": True}, {"name": "Focus"}, {"name": "B", "yours": True}, {"name": "Movie"},
            {"name": "C", "yours": True}]

    def moved(self, case):
        """The list after the page's calls, made with the real move_preset; and the menu's answer."""
        out = node("preset_move_runner.js", {"presets": self.LIST, **case})
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            m.config.data["presets"] = [{"name": p["name"], "states": {}} for p in self.LIST]
            for fn, name, step in out["calls"]:
                self.assertEqual(fn, "move_preset")
                m.move_preset(name, step)
            names = m.preset_names()
            m._stop.set()
        return names, out

    def yours(self, names):
        return [n for n in names if n in ("A", "B", "C")]

    def test_dragging_takes_the_place_of_the_card_you_drop_on(self):
        self.assertEqual(self.yours(self.moved({"drag": ["C", "A"]})[0]), ["C", "A", "B"])
        self.assertEqual(self.yours(self.moved({"drag": ["A", "B"]})[0]), ["B", "A", "C"])

    def test_move_earlier_and_later_step_past_the_neighbour_you_see(self):
        self.assertEqual(self.yours(self.moved({"menu": "B", "press": "Move earlier"})[0]), ["B", "A", "C"])
        self.assertEqual(self.yours(self.moved({"menu": "B", "press": "Move later"})[0]), ["A", "C", "B"])

    def test_the_ends_of_a_group_cannot_go_further(self):
        self.assertEqual(self.moved({"menu": "A"})[1]["disabled"], [True, False])
        self.assertEqual(self.moved({"menu": "C"})[1]["disabled"], [False, True])
        self.assertEqual(self.moved({"menu": "Focus"})[1]["disabled"], [True, False])


class EveryPresetDropdown(unittest.TestCase):
    def test_no_dropdown_builds_its_own_flat_list_of_presets(self):
        flat = re.findall(r"\(S\.data\.presets \|\| \[\]\)\.map\(p => \[", SETUP)
        self.assertEqual(flat, [], "a preset list that is not grouped: use presetGroups()")
        self.assertGreaterEqual(len(re.findall(r"presetGroups\(", SETUP)), 10)

    def test_the_selects_that_list_presets_are_filled_by_optionNodes(self):
        for marker in ('class: "auto-look", "aria-label": `Look for the scene', 'class: "sched-action"', 'class: "sched-then"',
                       'id: "phone-action"', '"aria-label": "Add a key for a preset"', 'class: "auto-look", "aria-label": `Look while'):
            at = SETUP.index(marker)
            self.assertIn("optionNodes(", SETUP[at:at + 700], marker)


if __name__ == "__main__":
    unittest.main()
