"""The phone page's Home (phone.html): six presets and "All N presets", which don't move after a tap; the last change with
Undo and Redo beside it; the power button's three states; names that read on the palest tile; and what Glowstage sends."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.paths import UI_DIR
from glowstage.remote import Remote
from tests.test_remote import FakeLight

PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8").replace("\r\n", "\n")
STYLE = PHONE[PHONE.index("<style>"):PHONE.index("</style>")]
RUNNER = Path(__file__).parent / "phone_home_runner.js"
NODE = shutil.which("node")


def preset(name: str, music: bool = False) -> dict:
    return {"name": name, "effects": ["music_party"] if music else [], "colors": ["#ffffff"], "off": False}


NAMES = [f"P{i:02}" for i in range(12)]
TWELVE = [preset(n, music=n in ("P10", "P11")) for n in NAMES]


def names(buttons: list[dict]) -> list[str]:
    return [b["name"] for b in buttons]


def active(buttons: list[dict]) -> list[str]:
    return [b["name"] for b in buttons if b["active"] and b["pressed"] == "true"]


@unittest.skipUnless(NODE, "needs Node on the PATH")
class Home(unittest.TestCase):
    def run_page(self, state: dict, *steps) -> list[dict]:
        out = subprocess.run([NODE, str(RUNNER), str(UI_DIR / "phone.html"), json.dumps({"state": state, "steps": steps})],
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        result = json.loads(out.stdout)
        self.assertNotIn("crash", result)
        return result["snapshots"]

    def test_the_active_one_then_the_used_ones_then_the_first(self):
        start = self.run_page({"presets": TWELVE, "active": "P07", "recent": ["P11", "P07", "Gone", "P03"]})[0]
        self.assertEqual(names(start["short"]), ["P07", "P11", "P03", "P00", "P01", "P02"])
        self.assertEqual(active(start["short"]), ["P07"])
        self.assertEqual(start["more"], {"hidden": False, "text": "All 12 presets", "expanded": "false"})

    def test_an_older_glowstage_without_recent_still_works(self):
        start = self.run_page({"presets": TWELVE, "active": ""})[0]
        self.assertEqual(names(start["short"]), NAMES[:6])

    def test_six_or_fewer_have_no_button(self):
        start = self.run_page({"presets": TWELVE[:6], "active": "P05", "recent": ["P04"]})[0]
        self.assertEqual(names(start["short"]), NAMES[:6])
        self.assertTrue(start["more"]["hidden"])

    def test_a_tap_marks_it_where_it_is_and_nothing_moves(self):
        _, tapped, polled, back = self.run_page({"presets": TWELVE, "active": "", "recent": []},
                                                ("tap", "P04"), ("pc", {"recent": ["P04"]}), ("front", None))
        self.assertEqual(names(tapped["short"]), NAMES[:6])
        self.assertEqual(active(tapped["short"]), ["P04"])
        self.assertEqual(tapped["requests"], [{"do": "preset", "name": "P04"}])
        self.assertEqual(names(polled["short"]), NAMES[:6])
        self.assertEqual(names(back["short"]), ["P04", "P00", "P01", "P02", "P03", "P05"])      # (worked out again)

    def test_a_poll_keeps_the_order_and_added_removed_or_renamed_presets_redo_it(self):
        renamed = [preset("Renamed")] + TWELVE[1:]
        snaps = self.run_page({"presets": TWELVE, "active": ""},
                              ("pc", {"recent": ["P09"], "active": "P08"}), ("poll", None),
                              ("pc", {"presets": renamed}), ("poll", None),
                              ("pc", {"presets": renamed + [preset("New")], "active": "New"}), ("poll", None),
                              ("pc", {"presets": renamed, "active": "", "recent": []}), ("poll", None))
        self.assertEqual(names(snaps[2]["short"]), NAMES[:6])                                   # (another one active: not in the six)
        self.assertEqual(active(snaps[2]["short"]), [])
        self.assertEqual(names(snaps[4]["short"]), ["P08", "P09", "Renamed", "P01", "P02", "P03"])
        self.assertEqual(names(snaps[6]["short"])[:2], ["New", "P09"])
        self.assertEqual(names(snaps[8]["short"]), ["Renamed"] + NAMES[1:6])

    def test_all_presets_opens_in_place_in_groups_and_closes_again(self):
        _, opened, tapped, closed = self.run_page({"presets": TWELVE, "active": "P00"}, ("more", None), ("tap", "P11"), ("more", None))
        self.assertEqual(opened["short"], [])
        self.assertEqual([(g["title"], g["names"]) for g in opened["groups"]],
                         [("Lighting", NAMES[:10]), ("Moves to the music", ["P10", "P11"])])
        self.assertEqual(opened["more"], {"hidden": False, "text": "Show fewer", "expanded": "true"})
        self.assertEqual(opened["focusedHeading"], "Lighting")
        self.assertEqual(active(tapped["groups"][1]["buttons"]), ["P11"])
        self.assertEqual(active(tapped["groups"][0]["buttons"]), [])
        self.assertEqual(closed["groups"], [])
        self.assertEqual(names(closed["short"]), NAMES[:6])
        self.assertEqual(closed["more"]["text"], "All 12 presets")

    def test_the_last_change_carries_undo_and_redo(self):
        before = {"what": "Preset Warm evening", "by": "Schedule", "at": 100}
        nothing, changed = self.run_page({}, ("pc", {"lastChange": before, "canUndo": True}), ("poll", None))[::2]
        undone = self.run_page({"lastChange": before, "canRedo": True})[0]
        self.assertFalse(nothing["row"])
        self.assertEqual((changed["row"], changed["undo"], changed["redo"]), (True, True, False))
        self.assertIn("Last change: Preset Warm evening · Schedule", changed["last"])
        self.assertEqual((undone["undo"], undone["redo"]), (False, True))

    def test_the_power_button_says_off_some_or_all(self):
        def lights(*on):
            return {"lights": [{"id": str(i), "name": str(i), "on": o, "brightness": 50, "online": True, "color": "#ffffff"}
                               for i, o in enumerate(on)], "on": sum(on), "free": sum(on), "count": len(on)}
        for state, want in ((lights(False, False), ("false", False, False)), (lights(True, False), ("mixed", False, True)),
                            (lights(True, True), ("true", True, False))):
            power = self.run_page(state)[0]["power"]
            self.assertEqual((power["pressed"], power["on"], power["some"]), want)
        left = lights(True, True, False)              # (a light you leave alone, or one that doesn't answer, doesn't count)
        left["lights"][2]["locked"] = True
        self.assertEqual(self.run_page(left)[0]["power"]["pressed"], "true")


class Markup(unittest.TestCase):
    def test_undo_and_redo_sit_with_the_last_change_and_are_named(self):
        row = PHONE[PHONE.index('id="change-row"'):PHONE.index('<section id="changes"')]
        for needle in ('id="last-change"', 'id="undo" type="button" aria-label="Undo last change"',
                       'id="redo" type="button" aria-label="Redo last undone change"'):
            self.assertIn(needle, row)
        self.assertNotIn("Change your mind", PHONE)
        self.assertRegex(STYLE, r"\.chip \{[^}]*min-height: 44px")
        self.assertRegex(STYLE, r"\.change-row\[hidden\] \{ display: none; \}")

    def test_the_power_states_differ_without_color(self):
        self.assertRegex(STYLE, r"\.power\.is-some \{[^}]*border: 4px solid")
        forced = STYLE[STYLE.index("@media (forced-colors: active)"):]
        self.assertRegex(forced, r"\.power\.is-some \{ border: 4px dashed Highlight; \}")


class Contrast(unittest.TestCase):
    """White text on the dark band under a preset's name, over the palest art there can be."""

    @staticmethod
    def luminance(rgb) -> float:
        lin = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def test_the_name_reads_on_white_and_cream(self):
        span = re.search(r"\.preset span \{([^}]*)\}", STYLE).group(1)
        alpha, stop = re.search(r"linear-gradient\(180deg, rgba\(0,0,0,0\), rgba\(0,0,0,(\.\d+)\) (\d+)px\)", span).groups()
        # the letters start below the fade: the top padding is at least as high as the fade (also on the smaller tiles)
        tops = [int(re.search(r"padding:\s*(\d+)px", span).group(1)),
                int(re.search(r"\.looks \.preset span \{ padding: (\d+)px", STYLE).group(1))]
        self.assertTrue(all(t >= int(stop) for t in tops), tops)
        for art in ((255, 255, 255), (255, 244, 214), (255, 230, 204), (242, 245, 255)):
            under = [c * (1 - float(alpha)) for c in art]
            ratio = 1.05 / (self.luminance(under) + 0.05)
            self.assertGreaterEqual(ratio, 4.5, art)


class FromGlowstage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m._register(FakeLight("desk"))
        self.r = Remote(self.m, self.config, host="127.0.0.1")

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_recent_is_names_of_presets_that_exist_and_no_more(self):
        self.config.data["presets"] = [{"name": f"N{i}", "states": {}} for i in range(9)]
        self.config.data["settings"]["recent_presets"] = ["N3", "Deleted", "N3", 5, "N1", "N8", "N7", "N6", "N5", "N4"]
        state = self.r.state()
        self.assertEqual(state["recent"], ["N3", "N1", "N8", "N7", "N6", "N5"])
        self.assertEqual({k for p in state["presets"] for k in p}, {"name", "effects", "colors", "off"})

    def test_nothing_used_yet(self):
        self.assertEqual(self.r.state()["recent"], [])


if __name__ == "__main__":
    unittest.main()
