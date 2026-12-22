"""Setup -> Lights opens on the lights: the heading and the count line, then the lights (the ones that need you first, the rest in
their own order), then "Your groups" as a compact part below them. The button is "Find new lights" and still starts a search.
The code is cut out of glowstage/ui/setup.js and run with Node (tests/lights_first_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "lights_first_runner.js"


def dev(id, name, **o):
    return {"id": id, "name": name, "kind": "wled", "online": True, "paired": True, "hidden": False, "zones": [], "state": {"on": False}, **o}


DEVICES = [dev("a", "Alpha"), dev("b", "Bravo", online=False, error="Not answering"), dev("c", "Charlie"),
           dev("d", "Delta", paired=False, online=False), dev("e", "Echo", online=False)]


def run(devices=DEVICES, groups=()):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"devices": devices, "groups": list(groups)}), capture_output=True,
                         text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class LightsFirst(unittest.TestCase):
    def test_lights_come_before_the_groups(self):
        r = run(groups=[{"name": "Desk", "ids": ["a"]}])
        self.assertGreaterEqual(r["firstRowAt"], 0)
        self.assertGreater(r["groupsAt"], r["firstRowAt"])

    def test_lights_that_need_you_come_first_the_rest_keep_their_order(self):
        # Delta (not paired) and Bravo (offline with an error) first, in their own order; Echo is merely off the network
        self.assertEqual(run()["names"], ["Bravo", "Delta", "Alpha", "Charlie", "Echo"])

    def test_nothing_that_needs_you_leaves_the_order_alone(self):
        self.assertEqual(run([dev("a", "Alpha"), dev("b", "Bravo")])["names"], ["Alpha", "Bravo"])

    def test_count_line_says_what_is_going_on(self):
        self.assertEqual(run()["count"], "5 lights · 1 needs pairing · 1 not answering")
        self.assertEqual(run([dev("a", "Alpha"), dev("b", "Bravo")])["count"], "2 lights")
        self.assertEqual(run([dev("a", "Alpha")])["count"], "1 light")
        self.assertEqual(run([dev("a", "Alpha"), dev("d", "Delta", paired=False, online=False)])["count"], "2 lights · 1 needs pairing")

    def test_no_lights_no_count_line_and_no_groups_part(self):
        r = run([])
        self.assertIsNone(r["count"])
        self.assertEqual(r["groupsAt"], -1)

    def test_the_search_button_is_renamed_and_still_searches(self):
        f = run()["find"]
        self.assertEqual(f["text"], "Find new lights")
        self.assertEqual(f["calls"], [["search"]])
        self.assertEqual(f["toasts"], ["Looking for lights on your network…"])

    def test_groups_are_one_compact_head_row(self):
        r = run(groups=[{"name": "Desk", "ids": ["a"]}, {"name": "Bed", "ids": ["c"]}])
        self.assertTrue(r["makeInHead"])
        self.assertEqual(r["groupsText"].count("Desk"), 1)     # (the rows name them, the head doesn't say it again)
        self.assertNotIn("none yet", r["groupsText"])
        none = run()
        self.assertIn("· none yet", none["groupsText"])
        self.assertFalse(none["makeDisabled"])


if __name__ == "__main__":
    unittest.main()
