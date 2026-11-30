"""The stage editor's pointer and keyboard code (glowstage/ui/stage.js), run under Node with a small fake page
(tests/stage_runner.js), and what the show does with an odd saved layout (stage_spans)."""

import json
import math
import shutil
import subprocess
import unittest
from pathlib import Path

from glowstage.devices.base import Device
from glowstage.show import stage_spans

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "stage_runner.js"
STRIP = {"strip": {"start": 0.2, "end": 0.5, "layer": "front", "custom": False}}
ONE = [{"id": "strip", "a": 0.2, "b": 0.5}]


def run(case, **kw):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"case": case, **kw}), capture_output=True,
                         text=True, encoding="utf-8", check=True, cwd=ROOT, timeout=60).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Dragging(unittest.TestCase):
    def test_a_click_with_a_shaky_hand_moves_nothing(self):
        r = run("click", fixtures=ONE, stage=STRIP)
        self.assertEqual(r["calls"], [])

    def test_a_drag_saves_once_at_the_end(self):
        r = run("drag", fixtures=ONE, stage=STRIP)
        self.assertTrue(r["grabbed"])
        self.assertFalse(r["grabbedAfter"])
        self.assertEqual(len(r["calls"]), 1)
        name, dev, (start, end, layer) = r["calls"][0]
        self.assertEqual((name, dev, layer), ("set_stage", "strip", "front"))
        self.assertAlmostEqual(end - start, 0.3)
        self.assertLessEqual(end, 1.0)       # (dragged far to the right: it stops at the edge)

    def test_a_drag_whose_pointer_is_taken_away_lets_go(self):
        r = run("lost", fixtures=ONE, stage=STRIP)
        self.assertFalse(r["grabbedAfter"])
        self.assertEqual(len(r["calls"]), 1)

    def test_another_finger_or_the_right_button_does_not_take_over(self):
        r = run("second", fixtures=ONE, stage=STRIP)
        self.assertEqual(r["afterOther"], {})
        self.assertTrue(r["stillGrabbed"])
        self.assertEqual(len(r["calls"]), 1)
        self.assertFalse(r["rightButtonGrabs"])

    def test_a_stage_without_width_saves_nothing_odd(self):
        r = run("noWidth", fixtures=ONE, stage=STRIP)
        self.assertEqual(r["pending"], {})
        self.assertEqual(r["calls"], [])

    def test_a_resize_during_a_drag_does_not_make_the_light_jump(self):
        r = run("resize", fixtures=ONE, stage=STRIP)
        a = r["before"]["strip"]["start"]
        b = r["after"]["strip"]["start"]
        # (the pointer moved 10 px left after the resize, on a stage 374 px wide: only that move counts)
        self.assertAlmostEqual(r["same"]["strip"]["start"], a, places=3)      # (no jump at the resize)
        self.assertAlmostEqual(b - a, -10 / 374, places=2)

    def test_a_light_on_the_back_wall_that_is_only_shaken_stays_auto(self):
        r = run("backJitter", fixtures=[{"id": "wall", "layer": "back"}],
                stage={"wall": {"start": 0, "end": 1, "layer": "back", "custom": False}})
        self.assertEqual(r["calls"], [])

    def test_a_narrow_light_takes_the_nearer_end(self):
        # 0.4..0.419 is 14 px wide: a press 3 px from the right end is the right end, not the left one
        r = run("narrowEdge", fixtures=[{"id": "strip", "a": 0.4, "b": 0.419}],
                stage={"strip": {"start": 0.4, "end": 0.419, "layer": "front", "custom": False}},
                x=26 + 0.419 * 748 - 3)
        self.assertEqual(r["mode"], "right")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Keyboard(unittest.TestCase):
    def test_a_bulb_saved_wide_can_still_reach_the_right_edge(self):
        stage = {"bulb": {"start": 0.3, "end": 0.7, "layer": "front", "custom": True}}
        r = run("key", fixtures=[{"id": "bulb", "a": 0.465, "b": 0.535, "type": "bulb"}], stage=stage,
                focus="bulb", key="ArrowRight", times=30)
        start, end = r["calls"][-1][2][:2]
        self.assertAlmostEqual(end - start, 0.07, places=2)
        self.assertGreater(end, 0.95)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class SourceChecks(unittest.TestCase):
    """What can't be tried without a real window: read from the code."""
    JS = (ROOT / "glowstage" / "ui" / "stage.js").read_text(encoding="utf-8")

    def test_the_canvas_follows_a_changed_scale(self):
        self.assertIn("devicePixelRatio || 1) !== ST.dpr", self.JS)

    def test_the_buttons_keep_the_focus_when_they_are_drawn_again(self):
        for act in ("flip", "move", "auto"):
            self.assertIn(f'"data-act": "{act}"', self.JS)
        self.assertIn("keepFocus", self.JS)

    def test_a_light_that_is_hidden_is_not_the_one_the_keys_move(self):
        self.assertIn("!d.hidden", self.JS)
        self.assertNotIn("ST.focus && byId(ST.focus)", self.JS.split("const focusLight")[1].split("\n", 1)[1])


class Thing(Device):
    def __init__(self, dev_id, kind="wled", pixels=60):
        super().__init__(dev_id, dev_id)
        self.kind, self.group, self.pixel_count = kind, "room", pixels

    def desk_item(self):
        return ""


class OddLayouts(unittest.TestCase):
    def setUp(self):
        self.devices = [Thing("strip", pixels=120), Thing("bulb", pixels=1)]
        self.auto = stage_spans(self.devices)

    def spans(self, layout):
        return stage_spans(self.devices, layout)

    def test_numbers_outside_the_stage_are_pulled_in(self):
        self.assertEqual(self.spans({"strip": [-0.5, 3, "front"]})["strip"], (0.0, 1.0, "front"))

    def test_unreadable_places_leave_the_automatic_one(self):
        for odd in (["a", "b"], [None, 0.5], [float("nan"), 0.5], [0, float("inf")], [0.1], "0.1,0.5", 7, None, {}, [[1], 2]):
            with self.subTest(odd=odd):
                self.assertEqual(self.spans({"strip": odd})["strip"], self.auto["strip"])

    def test_a_layout_that_is_not_a_table_is_ignored(self):
        for odd in (None, [], "x", [["strip", 0, 1]]):
            self.assertEqual(self.spans(odd), self.auto)

    def test_an_unknown_layer_is_the_front(self):
        self.assertEqual(self.spans({"bulb": [0.2, 0.4, "ceiling"]})["bulb"], (0.2, 0.4, "front"))

    def test_a_light_that_is_gone_is_not_in_the_show(self):
        self.assertNotIn("old", self.spans({"old": [0, 1, "front"]}))

    def test_every_place_is_finite_and_in_range(self):
        for a, b, _ in self.spans({"strip": ["0.25", 2], "bulb": [0.9, 0.1]}).values():
            self.assertTrue(math.isfinite(a) and math.isfinite(b) and 0 <= a <= 1 and 0 <= b <= 1)


if __name__ == "__main__":
    unittest.main()
