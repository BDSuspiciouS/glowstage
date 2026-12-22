"""The Light show page: every light's name on the stage can be read (tests/stage_labels_runner.js runs the placement from
glowstage/ui/stage.js), there is one way to choose the show's lights, and "How it works" and the 400 styles link sit with
what they belong to."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "stage_labels_runner.js"
HTML = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
PAGE = HTML[HTML.index('<section id="page-show"'):HTML.index("<!-- Setup -->")]


def run(**case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True,
                         text=True, encoding="utf-8", check=True, cwd=ROOT, timeout=60).stdout
    return json.loads(out)


def overlaps(a, b):
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


# the sample's crowded corner: a wide strip (the keyboard) at the front row, a bulb right above it, two lights side by
# side at the right edge
W, H = 600, 240


def light(name, x0, x1, y, kind="strip"):
    return {"name": name, "type": kind, "layer": "front", "x0": x0, "x1": x1, "y": y}


CROWD = [light("Desk strip", 26, 400, 96), light("Monitor", 90, 360, 136), light("Keyboard", 148, 312, 216, "keys"),
         light("Bedside lamp", 260, 300, 176, "bulb"), light("Commander Core", 478, 526, 136, "pc"),
         light("QCK Prism XL", 530, 574, 96, "pc")]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Names(unittest.TestCase):
    def check(self, r, w, h, fixed=()):
        tapes = [dict(t, h=r["tapeH"]) for t in r["tapes"]]
        for i, t in enumerate(tapes):
            self.assertTrue(t["x"] >= 0 and t["y"] >= 0 and t["x"] + t["w"] <= w and t["y"] + t["h"] <= h, f"outside: {t}")
            for other in tapes[i + 1:]:
                self.assertFalse(overlaps(t, other), f"{t['name']} on the name {other['name']}")
            for box in [*r["boxes"], *fixed]:
                self.assertFalse(overlaps(t, box), f"{t['name']} on {box['name']}")

    def words(self, r, w, h):
        seat = h - 22
        fixed = [{"name": "Back wall", "x": 20, "y": 15, "w": 58, "h": 14}, {"name": "Left", "x": 16, "y": seat - 3, "w": 26, "h": 14},
                 {"name": "Right", "x": w - 48, "y": seat - 3, "w": 32, "h": 14}]
        if r["you"]:
            fixed.append({"name": "You", "x": r["you"]["x"], "y": r["you"]["y"], "w": 19, "h": 14})
        return fixed

    def test_a_crowded_stage_keeps_every_name_readable(self):
        r = run(w=W, h=H, fixtures=CROWD)
        self.assertEqual(sorted(t["name"] for t in r["tapes"]), sorted(f["name"] for f in CROWD))
        self.check(r, W, H, self.words(r, W, H))

    def test_narrow_stages_too(self):
        for w in (430, 500, 760):
            with self.subTest(w=w):
                k = (w - 52) / (W - 52)
                lights = [dict(f, x0=26 + (f["x0"] - 26) * k, x1=26 + (f["x1"] - 26) * k) for f in CROWD]
                r = run(w=w, h=H, fixtures=lights)
                self.check(r, w, H, self.words(r, w, H))

    def test_you_is_not_under_a_light(self):
        r = run(w=W, h=H, fixtures=CROWD)
        you = {"x": r["you"]["x"], "y": r["you"]["y"], "w": 19, "h": 14}
        for box in r["boxes"]:
            self.assertFalse(overlaps(you, box), box["name"])

    def test_you_is_left_out_when_a_light_fills_its_place(self):
        r = run(w=W, h=H, fixtures=[light("Wall of light", 26, 574, H - 22, "keys"), light("More", 26, 574, H - 34, "keys")])
        self.assertIsNone(r["you"])

    def test_names_are_placed_again_only_when_the_layout_changes(self):
        r = run(w=W, h=H, fixtures=CROWD)
        self.assertTrue(r["kept"])
        self.assertTrue(r["moved"])

    def test_the_same_boxes_give_the_same_places(self):
        labels = [{"w": 90, "box": {"x": 100, "y": 100, "w": 60, "h": 20}, "home": {"x": 100, "y": 125}} for _ in range(6)]
        r = run(w=300, h=200, labels=labels)
        self.assertEqual(r["spots"], r["again"])

    def test_below_first_then_above_then_beside(self):
        one = {"w": 60, "box": {"x": 100, "y": 100, "w": 80, "h": 10}, "home": {"x": 100, "y": 115}}

        def spot(*blocked):
            return run(w=400, h=300, labels=[one], blocked=list(blocked))["spots"][0]

        under, over = {"x": 0, "y": 111, "w": 400, "h": 60}, {"x": 0, "y": 40, "w": 400, "h": 52}
        self.assertEqual(spot(), {"x": 100, "y": 115})
        self.assertLess(spot(under)["y"], 100)
        beside = spot(under, over)
        self.assertGreater(beside["x"], 180)


class Page(unittest.TestCase):
    def test_one_way_to_choose_the_lights_of_the_show(self):
        self.assertNotIn('id="show-lights"', HTML)
        self.assertNotIn('$("#show-lights")', APP)
        # ("Choose lights" is Save as preset's own button, nowhere else)
        save = APP[APP.index("function openSavePreset() {"):]
        self.assertNotIn("Choose lights", HTML + APP.replace(save[:save.index("\n}\n")], ""))
        self.assertEqual(PAGE.count('id="show-lights-pick"'), 1)
        self.assertIn('$("#show-lights-pick").addEventListener("click", openShowLights)', APP)

    def test_how_it_works_is_under_the_lead_line(self):
        head = PAGE[:PAGE.index("</header>")]
        self.assertLess(head.index('id="show-sub"'), head.index('data-fold="info:show-how"'))
        self.assertIn('id="show-how"', head)
        self.assertNotIn("control-note", PAGE)

    def test_the_400_styles_link_is_in_the_listen_to_row(self):
        start = PAGE.index('data-fold="show:listen"')
        self.assertIn('id="show-ai-get"', PAGE[start:PAGE.index("</details>", start)])
        self.assertEqual(len(re.findall('id="show-ai-get"', PAGE)), 1)
        self.assertIn('$("#show-ai-get").hidden = !g || g.installed;', APP)


if __name__ == "__main__":
    unittest.main()
