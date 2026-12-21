"""A dropdown that lists presets shows its own choices first and then the presets in two groups, Lighting and Moves to the
music, in the order of the Presets page. The helpers are cut out of glowstage/ui/setup.js and run with Node
(tests/preset_groups_runner.js); the Schedule selects come from tests/schedule_rows_runner.js. Nothing here reads the clock."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
SETUP = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
PRESETS = [
    {"name": "Focus", "effects": ["static"]},
    {"name": "Beat", "effects": ["music_pulse"]},
    {"name": "Movie", "effects": []},
    {"name": "Bars", "effects": ["music_bars"]},
]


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
