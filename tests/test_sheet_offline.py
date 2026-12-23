"""A light that doesn't answer: its panel says so first, with what to do and a "Try again" that really tries the light again,
the head of the panel for several lights names the trouble, and its tile on Home looks unlit.

Runs the page's own code with Node (tests/sheet_offline_runner.js) and the manager with fake lights: nothing real is touched."""
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager

RUNNER = Path(__file__).parent / "sheet_offline_runner.js"
UI = Path(__file__).parent.parent / "glowstage" / "ui"
DRIVERS = [{"kind": "wled", "title": "WLED"}, {"kind": "hue", "title": "Hue", "hub": True}, {"kind": "nanoleaf", "title": "Nanoleaf"}]
ODD = ("[object", "undefined", "NaN")


def run(job):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"drivers": DRIVERS, **job}), capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    for word in ODD:
        if word in out.stdout:
            raise AssertionError(f"{word} on screen: {out.stdout}")
    return json.loads(out.stdout)


def light(ident="a", name="Monitor", kind="wled", online=False, **more):
    return {"id": ident, "name": name, "kind": kind, "online": online, "state": {"on": True, "brightness": 80}, **more}


def box(dev):
    return run({"case": "box", "devices": [dev], "selected": [dev["id"]]})


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheBox(unittest.TestCase):
    def test_a_light_that_does_not_answer(self):
        r = box(light())
        self.assertFalse(r["hidden"])
        self.assertEqual(r["title"], "Monitor isn't answering")
        self.assertTrue(r["tip"].startswith("Check it has power and is on the same Wi-Fi."))     # (the note's own words)
        self.assertEqual(r["later"], "What you pick here shows when it answers again.")
        self.assertEqual((r["retry"], r["fix"], r["fixLabel"], r["primary"]), ("Try again", "Show in Setup", "Show Monitor in Setup", False))

    def test_one_that_reconnects_by_itself_has_no_try_again(self):
        r = box(light(kind="razer"))
        self.assertFalse(r["retry"])
        self.assertIn("Razer Synapse", r["tip"])
        self.assertEqual(box(light(kind="qmk"))["retry"], "Try again")

    def test_not_paired(self):
        r = box(light(name="Floor lamp", kind="hue", paired=False))
        self.assertEqual(r["title"], "Floor lamp isn't paired yet")
        self.assertEqual(r["later"], "What you pick here shows once it is paired.")
        self.assertFalse(r["retry"])
        self.assertEqual((r["fix"], r["fixLabel"], r["primary"]), ("Pair", "Pair Floor lamp", True))

    def test_no_box_for_a_light_that_answers_or_for_several(self):
        self.assertTrue(box(light(online=True))["hidden"])
        two = [light("a"), light("b")]
        self.assertTrue(run({"case": "box", "devices": two, "selected": ["a", "b"]})["hidden"])
        self.assertTrue(run({"case": "box", "devices": two})["hidden"])            # (all lights)

    def test_the_focus_goes_to_the_tab_when_it_answers_again(self):
        r = run({"case": "back", "devices": [light()], "selected": ["a"], "then": {"online": True}})
        self.assertEqual((r["hidden"], r["focus"]), (True, "#tabbtn-color"))

    def test_paired_from_the_box_the_window_closes_onto_the_tab(self):
        r = run({"case": "back", "devices": [light(paired=False)], "selected": ["a"], "then": {"online": True, "paired": True},
                 "focus": "#sheet-fix", "modal": True})
        self.assertEqual(r["opener"], "#tabbtn-color")

    def test_try_again_asks_for_this_light_and_says_checking(self):
        r = run({"case": "retry", "devices": [light()], "selected": ["a"]})
        self.assertEqual(r["log"][:2], [["retry_lights", ["a"]], "Checking\u2026"])
        self.assertEqual((r["after"], r["busy"]), ("Try again", "false"))

    def test_the_second_button(self):
        self.assertEqual(run({"case": "fix", "devices": [light(paired=False)], "selected": ["a"]}), ["pair a"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class HeadAndTile(unittest.TestCase):
    def words(self, *devs):
        return run({"case": "words", "devices": list(devs)})

    def test_one_is_named_more_are_counted(self):
        ok = light("o", "Desk", online=True)
        lamp = light("f", "Floor lamp", paired=False)
        self.assertEqual(self.words(ok), "")
        self.assertEqual(self.words(ok, light()), "Monitor isn't answering")
        self.assertEqual(self.words(ok, lamp), "Floor lamp isn't paired")
        self.assertEqual(self.words(light("a"), light("b")), "2 aren't answering")
        self.assertEqual(self.words(light("a"), light("b"), lamp), "2 aren't answering \u00b7 1 not paired")
        self.assertEqual(self.words(light(), lamp), "1 isn't answering \u00b7 1 not paired")

    def test_the_tile_of_a_silent_light_is_unlit_and_keeps_its_name(self):
        r = run({"case": "tile", "devices": [light()]})
        self.assertEqual(r, {"lit": False, "label": "Turn Monitor off", "sliderOff": True})
        self.assertTrue(run({"case": "tile", "devices": [light(online=True)]})["lit"])


class Silent(Device):
    def __init__(self, dev_id, kind="wled", answers=False):
        super().__init__(dev_id, dev_id)
        self.kind = kind
        self.answers = answers
        self.asked = 0
        self.sent = threading.Event()
        self.got = None

    def connect(self):
        self.asked += 1
        if not self.answers:
            raise OSError("timed out")
        self.online = True

    def apply(self, state):
        self.got = state
        self.sent.set()


class TryAgain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)               # (built, never started: no OpenRGB, Razer, SteelSeries or search)

    def tearDown(self):
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def add(self, *args, **more):
        dev = Silent(*args, **more)
        self.m._register(dev)
        return dev

    def test_tries_the_named_light_now_and_waits_for_the_answer(self):
        a, b = self.add("wled:1"), self.add("wled:2")
        a.answers = True
        self.m.retry_lights(["wled:1"])
        self.assertEqual((a.asked, a.online, b.asked), (1, True, 0))

    def test_all_of_them_but_not_the_ones_that_reconnect_by_themselves(self):
        a, keys, razer, fine = self.add("wled:1"), self.add("qmk:1", "qmk"), self.add("razer:1", "razer"), self.add("wled:2")
        fine.online = True
        self.m.retry_lights()
        self.assertEqual((a.asked, keys.asked, razer.asked, fine.asked), (1, 1, 0, 0))

    def test_what_was_picked_meanwhile_is_sent_when_it_answers(self):
        a = self.add("wled:1")
        self.m.update(["wled:1"], {"mode": "color", "on": True, "color": "#00ff00"}, by_hand=True)
        a.answers = True
        self.m.retry_lights(["wled:1"])
        self.assertTrue(a.sent.wait(5))
        self.assertEqual(a.got.color, "#00ff00")

    def test_the_window_asks_through_the_api(self):
        a = self.add("wled:1")
        api = Api(SimpleNamespace(manager=self.m))
        self.assertTrue(api.retry_lights(["wled:1"])["ok"])
        self.assertEqual(a.asked, 1)
        for bad in ("wled:1", ["nope"], [3]):
            self.assertFalse(api.retry_lights(bad)["ok"], bad)

    def test_the_note_on_home_tries_the_lights_too(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        self.assertNotIn('call("check_online")', app)        # (check_online is the look for a new version of Glowstage)
        self.assertIn('call("retry_lights")', app)


if __name__ == "__main__":
    unittest.main()
