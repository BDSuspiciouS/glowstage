"""The Effects tab's "Used last" looks and the jumps to each group of looks. The app keeps the looks you pick yourself
(the window, the phone, the tray), not what runs by itself; the tab shows up to four of them first, without a search, in
an order that stays put while it is open. The page code (glowstage/ui/app.js, with its own h()) runs with Node
(tests/look_used_runner.js)."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from glowstage.api import OWN_CALLS
from glowstage.config import Config
from glowstage.manager import DeviceManager
from tests.test_remote import FakeLight

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "look_used_runner.js"


def look(effect):
    return {"mode": "effect", "effect": effect}


class RecentLooksTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Config(Path(tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.addCleanup(self.m._stop.set)
        self.m._register(FakeLight("desk"))

    def pick(self, effect, by="You, in the window"):
        with self.m.cause(by):
            self.m.update(None, look(effect))

    def recent(self):
        return self.config["settings"]["recent_looks"]

    def test_picked_in_the_window_the_phone_or_the_tray_newest_first(self):
        self.pick("fire")
        self.pick("aurora", "Phone")
        self.pick("candle", "Tray")
        self.pick("fire")
        self.assertEqual(self.recent(), ["fire", "candle", "aurora"])

    def test_what_runs_by_itself_does_not_count(self):
        for by in ("Schedule 23:00", "Presets in turn", "Home Assistant", "Sleep timer", ""):
            self.pick("fire", by)
        with self.m.cause("You, in the window"):
            self.m.start_show()                                     # (the light show's own change)
            self.config["presets"].append({"name": "Glow", "all": look("aurora")})
            self.m.apply_preset("Glow")
            self.m.update(None, {"speed": 70})
            self.m.update(None, {"mode": "color", "color": "#ff0000"})
        self.assertEqual(self.recent(), [])

    def test_at_most_eight_and_ids_that_are_gone_drop_out(self):
        for e in ("rainbow", "spectrum", "breathing", "wave", "gradient", "comet", "twinkle", "fire", "aurora"):
            self.pick(e)
        self.assertEqual((len(self.recent()), self.recent()[0]), (8, "aurora"))
        self.config["settings"]["recent_looks"] = ["no_such_look", 7, "fire", "game_cs2"]
        self.pick("candle")
        self.assertEqual(self.recent()[:2], ["candle", "fire"])
        self.assertNotIn("no_such_look", self.recent())
        self.config["settings"]["recent_looks"] = "not a list"
        self.pick("candle")
        self.assertEqual(self.recent(), ["candle"])

    def test_timer_game_and_unknown_looks_are_not_kept(self):
        for e in ("breathe", "countdown", "game_cs2", "no_such_look"):
            with self.m.cause("Command line"):
                self.m.note_look_used(look(e))
        self.assertEqual(self.recent(), [])

    def test_the_window_cannot_write_the_list_itself(self):
        self.assertIn("recent_looks", OWN_CALLS)


EFFECTS = [{"id": i, "name": n, "group": g, "uses": ["speed"]} for i, n, g in (
    ("rainbow", "Rainbow wave", "animation"), ("fire", "Fire", "animation"), ("aurora", "Aurora", "animation"),
    ("candle", "Candle", "animation"), ("ocean", "Ocean", "animation"), ("screen", "Screen sync", "animation"),
    ("music_party", "Party", "music"), ("game_cs2", "CS2", "game"))]
RECENT = ["aurora", "gone", "music_party", "fire", "screen", "ocean", "game_cs2"]


def light(effect):
    return {"id": effect, "state": {"mode": "effect", "effect": effect}}


def run(steps, recent=RECENT, devices=None):
    job = {"effects": EFFECTS, "recent": recent, "steps": steps, "devices": devices}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(job), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def used(state):
    order = state["order"]
    return order[1:order.index("#anim")] if order[0] == "#used" else []


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class UsedLastPageTests(unittest.TestCase):
    def test_four_come_first_and_keep_their_own_place_too(self):
        r = run([{}])[0]
        self.assertEqual(r["order"][:6], ["#used", "aurora", "music_party", "fire", "screen", "#anim"])
        self.assertEqual((r["order"].count("fire"), r["order"].count("ocean")), (2, 1))     # (ocean is fifth)
        self.assertEqual(len(r["names"]), len(set(r["names"])))     # (a screen reader hears two different names)
        self.assertIn("Fire, used last", r["names"])
        self.assertEqual(r["ids"], 0)
        for bad in ("[object", "undefined", "NaN"):
            self.assertNotIn(bad, r["text"])

    def test_none_when_there_are_none_or_the_value_is_no_list(self):
        for recent in ([], None, "fire", ["gone"]):
            r = run([{}], recent=recent)[0]
            self.assertNotIn("#used", r["order"], recent)
            self.assertEqual(r["jumps"], ["Animations", "Your PC", "Music"])

    def test_not_while_searching(self):
        r = run([{"query": "fire"}, {"query": ""}])
        self.assertEqual(r[0]["order"], ["#anim", "fire"])
        self.assertTrue(r[0]["jumpsHidden"])                       # (one group: nothing to jump between)
        self.assertEqual(used(r[1]), ["aurora", "music_party", "fire", "screen"])

    def test_the_order_stays_while_the_tab_is_open(self):
        new = ["candle"] + RECENT
        first = ["aurora", "music_party", "fire", "screen"]
        again = ["candle", "aurora", "music_party", "fire"]
        r = run([{"recent": new}, {"pick": "candle"}, {"tab": "effects"}])
        self.assertEqual([used(s) for s in r], [first, first, again])
        self.assertEqual(r[1]["calls"], ["candle"])
        r = run([{"recent": new}, {"open": True}])
        self.assertEqual([used(s) for s in r], [first, again])
        r = run([{"recent": new}, {"select": ["x"]}])              # (the panel for another light)
        self.assertEqual(used(r[1]), again)

    def test_a_look_these_lights_cannot_show_is_not_counted_among_the_four(self):
        # (renderPaintCard and renderFollowCard hide every card of such a look, the one in "Used last" too)
        code = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")
        for name in ("FOLLOW_ID", "PAINT_ID"):
            self.assertIn('for (const card of document.querySelectorAll(`#fx-grid [data-fx="${%s}"]`))' % name, code)

    def test_one_jump_for_each_group_and_it_goes_there(self):
        r = run([{"jump": "Music"}, {"tops": {"used": -900, "anim": -700, "pc": -10, "music": 500}}])
        self.assertEqual(r[0]["jumps"], ["Used last", "Animations", "Your PC", "Music"])
        self.assertEqual((r[0]["scrolled"], r[0]["focus"]), (["music"], "music"))
        self.assertEqual(r[1]["current"], ["Your PC"])             # (the group at the top of the list is marked)

    def test_the_pulse_switch_goes_only_where_it_does_nothing(self):
        r = run([{"pulse": True}, {"devices": [light("music_party"), light("fire")], "pulse": True},
                 {"devices": [light("fire")], "pulse": True}], devices=[light("music_party")])
        self.assertEqual([s["pulseHidden"] for s in r], [[False, True], [False, False], [False, False]])   # (Color keeps it)


if __name__ == "__main__":
    unittest.main()
