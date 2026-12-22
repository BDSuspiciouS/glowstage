"""Presets → Take turns lists your presets, in the groups of the Presets page. The list once came out as
"[object HTMLDivElement],[object HTMLDivElement]": a list inside a list, which the page's h() put on screen as text."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRESETS = [{"name": "Focus", "effects": []}, {"name": "Beat", "effects": ["music_pulse"]}, {"name": "Movie", "effects": []},
           {"name": "My desk", "effects": [], "yours": True}]


def run(case):
    p = subprocess.run([shutil.which("node"), str(HERE / "take_turns_runner.js")], input=json.dumps(case), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    if p.returncode:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TakeTurnsDialog(unittest.TestCase):
    def test_every_preset_is_a_tile_in_its_group(self):
        r = run({"presets": PRESETS, "last": ["Focus", "Movie"]})
        self.assertEqual(r["groups"], ["In turn", "Yours", "Moves to the music"])
        self.assertEqual(r["names"], ["Focus", "Movie", "My desk", "Beat"])
        self.assertNotIn("[object", r["text"])

    def test_no_heading_without_presets_of_your_own(self):
        self.assertEqual(run({"presets": PRESETS[:3], "last": ["Focus", "Beat"]})["groups"], ["In turn", "Lighting"])

    def test_the_ones_you_had_last_are_ticked(self):
        r = run({"presets": PRESETS, "last": ["My desk", "Beat"]})
        self.assertEqual((r["ticked"], r["canStart"]), (["Beat", "My desk"], True))
        self.assertEqual(r["names"][:2], ["Beat", "My desk"])      # (the ticked ones come first, in the order of your list)

    def test_the_page_builds_nodes_from_lists_in_lists(self):
        # (h() itself: every dialog and page is built with it; null and false are "nothing here")
        self.assertEqual(run({})["nested"], "abc")


if __name__ == "__main__":
    unittest.main()
