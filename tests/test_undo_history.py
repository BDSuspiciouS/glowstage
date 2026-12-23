"""Undo goes back further: the last ten big changes, one at a time, or to just before a chosen one;
Redo brings them back; steps that change nothing aren't kept; a light you leave alone stays out."""
import json
import tempfile
import unittest
import unittest.mock
import urllib.request
from pathlib import Path

from glowstage import commandline
from glowstage.commandline import Command
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.hotkeys import Hotkeys
from glowstage.manager import UNDO_STEPS, DeviceManager
from glowstage.remote import Remote

ALIVE = type("Alive", (), {"is_alive": lambda self: True})()


class FakeLight(Device):
    def __init__(self, dev_id, name=None):
        super().__init__(dev_id, name or dev_id)
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, name in (("desk", "Desk"), ("lamp", "Lamp")):
            self.m._register(FakeLight(i, name))
        self.m.update(None, {"on": True, "mode": "color", "color": "#000001", "brightness": 50})
        self.m.sleep._thread = ALIVE

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def color(self, i="desk"):
        return self.m.states[i].color

    def paint(self, n, what=None):
        """One remembered change: every light gets the color #0000nn."""
        color = f"#0000{n:02x}"
        self.m.remember(what or f"Color {n}")
        self.m.update(None, {"mode": "color", "color": color})
        return color

    def words(self):
        return [s["what"] for s in self.m.undo_history()["steps"]]


class Drags(Base):
    """A color or a brightness being dragged sends many changes a second: together they are one step."""
    def at(self, seconds):
        return unittest.mock.patch("glowstage.manager.time.time", return_value=1_800_000_000.0 + seconds)

    def test_a_drag_is_one_step_back_to_before_it(self):
        with self.at(0):
            before = self.paint(9, "Look Fire on Desk")
        for n in range(30):                                 # (three seconds: longer than the pause that ends a drag)
            with self.at(10 + n / 10):
                self.paint(100 + n, "Color on Desk")
        self.assertEqual(self.words(), ["Color on Desk", "Look Fire on Desk"])
        self.assertTrue(self.m.undo())
        self.assertEqual(self.color(), before)
        self.assertTrue(self.m.redo())
        self.assertEqual(self.color(), "#000081")           # (where the drag ended)

    def test_a_pause_or_another_change_starts_a_new_step(self):
        for at, n, what in ((0, 9, "Color on Desk"), (3, 2, "Color on Desk"), (3.5, 3, "Color on Lamp"), (4, 4, "Color on Desk")):
            with self.at(at):
                self.paint(n, what)
        self.assertEqual(self.words(), ["Color on Desk", "Color on Lamp", "Color on Desk", "Color on Desk"])

    def test_a_brightness_slider_is_one_step_that_says_where_it_ended_and_numbered_names_stay_apart(self):
        for at, n, what in ((0, 9, "Brightness 40% on Desk"), (0.2, 2, "Brightness 55% on Desk"), (0.4, 3, "Preset Mood 1"), (0.6, 4, "Preset Mood 2")):
            with self.at(at):
                self.paint(n, what)
        self.assertEqual(self.words(), ["Preset Mood 2", "Preset Mood 1", "Brightness 55% on Desk"])


class Steps(Base):
    def test_nothing_to_go_back_to_at_first(self):
        self.assertEqual(self.m.undo_history(), {"steps": [], "redo": []})
        self.assertFalse(self.m.undo())
        self.assertFalse(self.m.can_undo())
        self.assertFalse(self.m.can_redo())

    def test_several_steps_back_in_order(self):
        for n in (2, 3, 4):
            self.paint(n)
        for want in ("#000003", "#000002", "#000001"):
            self.assertTrue(self.m.undo())
            self.assertEqual(self.color(), want)
        self.assertFalse(self.m.undo())
        self.assertEqual(self.color(), "#000001")

    def test_the_newest_step_comes_first_with_its_words_and_time(self):
        self.paint(2, "First")
        self.paint(3, "Second")
        hist = self.m.undo_history()["steps"]
        self.assertEqual([s["what"] for s in hist], ["Second", "First"])
        self.assertTrue(all(isinstance(s["at"], float) and s["at"] > 0 for s in hist))
        self.assertEqual(len({s["id"] for s in hist}), 2)

    def test_only_the_last_ten_are_kept(self):
        for n in range(2, 2 + UNDO_STEPS + 3):          # (13 changes)
            self.paint(n)
        self.assertEqual(len(self.m.undo_history()["steps"]), UNDO_STEPS)
        went = 0
        while self.m.undo():
            went += 1
        self.assertEqual(went, UNDO_STEPS)
        self.assertEqual(self.color(), "#000004")       # (the three oldest steps fell off the end)

    def test_a_change_that_changed_nothing_is_not_a_step(self):
        self.paint(2)
        self.m.remember("Same again")
        self.m.update(None, {"color": "#000002"})        # (the lights are as they were)
        self.m.remember("And again")
        self.assertEqual(self.words(), ["Color 2"])
        self.m.remember("A refused one")                 # (remembered, then nothing happened)
        self.assertEqual(self.words(), ["Color 2"])
        self.assertTrue(self.m.undo())
        self.assertEqual(self.color(), "#000001")
        self.assertFalse(self.m.undo())

    def test_a_step_that_was_undone_by_hand_is_skipped(self):
        self.paint(2)
        self.m.update(None, {"color": "#000001"})         # (put back by hand, no step)
        self.assertFalse(self.m.can_undo())
        self.assertEqual(self.words(), [])

    def test_the_same_looks_twice_keep_one_step_with_the_newest_words(self):
        self.m.remember("From the tray")
        self.m.remember("Preset Cozy")
        self.m.update(None, {"color": "#000002"})
        self.assertEqual(self.words(), ["Preset Cozy"])

    def test_the_preset_name_comes_back_too(self):
        self.m.remember("Preset Warm white")
        self.m.apply_preset("Warm white")
        self.assertEqual(self.config["settings"]["active_preset"], "Warm white")
        self.m.undo()
        self.assertEqual(self.config["settings"]["active_preset"], "")

    def test_a_restart_starts_fresh(self):
        self.paint(2)
        other = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        try:
            self.assertFalse(other.can_undo())
        finally:
            other._stop.set()


class GoingBackToAStep(Base):
    def setUp(self):
        super().setUp()
        for n in (2, 3, 4, 5):
            self.paint(n)

    def test_back_to_just_before_a_chosen_step_takes_back_everything_after_it(self):
        steps = self.m.undo_history()["steps"]            # (newest first: 5, 4, 3, 2)
        pick = next(s for s in steps if s["what"] == "Color 3")
        self.assertTrue(self.m.undo_to(pick["id"]))
        self.assertEqual(self.color(), "#000002")         # (just before "Color 3")
        self.assertEqual(self.words(), ["Color 2"])

    def test_the_newest_step_is_one_step_back(self):
        newest = self.m.undo_history()["steps"][0]
        self.assertTrue(self.m.undo_to(newest["id"]))
        self.assertEqual(self.color(), "#000004")

    def test_the_oldest_step_goes_all_the_way(self):
        oldest = self.m.undo_history()["steps"][-1]
        self.assertTrue(self.m.undo_to(oldest["id"]))
        self.assertEqual(self.color(), "#000001")
        self.assertEqual(self.words(), [])

    def test_a_step_that_isnt_there_changes_nothing(self):
        self.assertFalse(self.m.undo_to(99999))
        self.assertFalse(self.m.undo_to("x"))
        self.assertEqual(self.color(), "#000005")
        self.assertEqual(len(self.words()), 4)


class Redo(Base):
    def test_redo_goes_forward_one_step_at_a_time(self):
        for n in (2, 3, 4):
            self.paint(n)
        pick = self.m.undo_history()["steps"][-1]
        self.m.undo_to(pick["id"])                        # (all three back)
        self.assertEqual(self.color(), "#000001")
        self.assertEqual([s["what"] for s in self.m.undo_history()["redo"]], ["Color 2", "Color 3", "Color 4"])
        for want in ("#000002", "#000003", "#000004"):
            self.assertTrue(self.m.redo())
            self.assertEqual(self.color(), want)
        self.assertFalse(self.m.redo())
        self.assertEqual(self.words(), ["Color 4", "Color 3", "Color 2"])      # (and Undo works again)
        self.m.undo()
        self.assertEqual(self.color(), "#000003")

    def test_redo_after_one_undo(self):
        self.paint(2)
        self.m.undo()
        self.assertTrue(self.m.can_redo())
        self.m.redo()
        self.assertEqual(self.color(), "#000002")
        self.assertFalse(self.m.can_redo())

    def test_a_new_change_ends_redo(self):
        self.paint(2)
        self.paint(3)
        self.m.undo()
        self.assertTrue(self.m.can_redo())
        self.paint(9)
        self.assertFalse(self.m.can_redo())
        self.assertFalse(self.m.redo())
        self.assertEqual(self.words(), ["Color 9", "Color 2"])

    def test_nothing_to_redo_at_first(self):
        self.assertFalse(self.m.redo())


class Locked(Base):
    def test_a_light_you_leave_alone_stays_out_of_every_step(self):
        self.m._register(FakeLight("bedside", "Bedside"))
        self.m.set_locked("bedside", True)
        own = self.m.states["bedside"].to_dict()
        for n in (2, 3):
            self.paint(n)
        self.m.update(["bedside"], {"brightness": 10}, by_hand=True)      # (changed by hand meanwhile)
        self.m.undo()
        self.m.undo()
        self.assertEqual(self.color(), "#000001")
        self.assertEqual(self.m.states["bedside"].brightness, 10)
        self.assertEqual(self.m.states["bedside"].color, own["color"])
        self.m.redo()
        self.assertEqual(self.m.states["bedside"].brightness, 10)
        for step in self.m._steps:
            self.assertNotIn("bedside", step.looks)


class Words(Base):
    """What each kind of change is called in the history."""

    def test_the_words_for_a_change_to_lights(self):
        d = self.m.describe_change
        self.assertEqual(d(None, {"on": False}), "All off")
        self.assertEqual(d(None, {"on": True}), "All on")
        self.assertEqual(d(["desk", "lamp"], {"on": False}), "All off")
        self.assertEqual(d(["desk"], {"on": False}), "Desk off")
        self.assertEqual(d(["desk"], {"mode": "color", "color": "#ff0000"}), "Color on Desk")
        self.assertEqual(d(None, {"mode": "effect", "effect": "fire"}), "Look Fire on all lights")
        self.assertEqual(d(["desk"], {"mode": "color"}, "Bed"), "Color on Bed")
        self.m._register(FakeLight("third"))
        self.assertEqual(d(["desk", "lamp"], {"mode": "color"}), "Color on 2 lights")

    def test_a_preset_from_the_window(self):
        from glowstage.api import Api
        api = Api.__new__(Api)
        api._app = type("A", (), {"manager": self.m})()
        api.apply_preset("Warm white")
        self.assertEqual(self.words(), ["Preset Warm white"])

    def test_the_window_asks_through_the_api(self):
        from glowstage.api import Api
        api = Api(type("A", (), {"manager": self.m})())
        self.assertEqual(api.undo()["ok"], False)
        self.assertEqual(api.redo()["error"], "There's nothing to redo")
        self.paint(2)
        self.paint(3)
        self.assertEqual(api.undo_to(True)["ok"], False)                  # (a number, not a yes)
        self.assertEqual(api.undo_to(12345)["ok"], False)
        oldest = self.m.undo_history()["steps"][-1]["id"]
        self.assertEqual(api.undo_to(oldest), {"ok": True, "result": None})
        self.assertEqual(self.color(), "#000001")
        self.assertEqual(api.redo(), {"ok": True, "result": None})
        self.assertEqual(self.color(), "#000002")

    def test_a_group_switch(self):
        self.m.create_group("Bed", ["lamp"])
        self.m.set_group_power("Bed", False)
        self.m.set_group_look("Bed", {"mode": "color", "color": "#ff0000", "on": True})
        self.assertEqual(self.words(), ["Color on Bed", "Bed off"])

    def test_a_command(self):
        commandline.run(self.m, Command(power="off", group="room"))
        commandline.run(self.m, Command(preset="Warm white"))
        self.assertEqual(self.words()[0], 'Command: --preset "Warm white"')
        self.assertEqual(Command(power="off").words(), "Command: --off")
        self.assertEqual(Command(color="#ff0000", brightness=40, group="Desk").words(),
                         "Command: --brightness 40 --color #ff0000 --group Desk")

    def test_a_long_text_is_cut(self):
        self.m.remember("x" * 500)
        self.m.update(None, {"color": "#000002"})
        self.assertLessEqual(len(self.words()[0]), 80)


class EveryWayBackIsOneStep(Base):
    """The tray, hotkeys, the phone's links and its page, the command line: each Undo is one step."""

    def setUp(self):
        super().setUp()
        self.paint(2)
        self.paint(3)

    def test_the_hotkey(self):
        Hotkeys(self.m)._pressed("undo")
        self.assertEqual(self.color(), "#000002")
        Hotkeys(self.m)._pressed("undo")
        self.assertEqual(self.color(), "#000001")

    def test_the_hotkeys_changes_are_steps_with_words(self):
        k = Hotkeys(self.m)
        k._pressed("lights")
        k._pressed("2")
        self.assertEqual(self.words()[:2], ["Preset Warm white", "All off"])
        k._pressed("undo")
        self.assertFalse(self.m.any_on())                   # (one step back: the preset is gone, the lights are still off)

    def test_the_tray(self):
        from types import SimpleNamespace
        from glowstage.tray import Tray
        tray = Tray.__new__(Tray)           # (without starting the icon)
        tray.app = SimpleNamespace(manager=self.m)
        items = {getattr(i, "text", None): i for i in tray._items()}
        # (a long list is grouped: the presets are in the submenus of their groups)
        presets = {x.text: x for i in items["Presets"].submenu.items for x in (i.submenu.items if i.submenu else [i])}
        presets["Warm white"](None)
        self.assertEqual(self.words()[0], "Preset Warm white")
        items["All lights off"](None)
        self.assertEqual(self.words()[:2], ["All off", "Preset Warm white"])
        undo = lambda: next(i for i in tray._items() if str(i.text).startswith("Undo"))
        undo()(None)                        # (one step back: the lights are on again, the preset still shows)
        self.assertTrue(self.m.any_on())
        self.assertEqual(self.config["settings"]["active_preset"], "Warm white")
        undo()(None)
        self.assertEqual(self.color(), "#000003")
        redo = next(i for i in tray._items() if str(i.text).startswith("Redo"))
        self.assertTrue(redo.visible)
        redo(None)
        self.assertEqual(self.config["settings"]["active_preset"], "Warm white")

    def test_the_phone_and_its_links(self):
        r = Remote(self.m, self.config, host="127.0.0.1")
        r.set_on(True)
        try:
            base, key = r.url().split("/?")[0], r.settings["token"]

            def get(path):
                with urllib.request.urlopen(f"{base}/do/{path}?k={key}", timeout=5) as resp:
                    return json.loads(resp.read())

            r.act({"do": "preset", "name": "Warm white"})
            r.act({"do": "color", "color": "#00ff00"})
            self.assertEqual(self.words()[:2], ["From your phone: Color on all lights", "From your phone: Preset Warm white"])
            r.act({"do": "undo"})                              # (the phone's page: one step)
            self.assertEqual(self.m.states["desk"].mode, "color")
            self.assertNotEqual(self.color(), "#00ff00")
            self.assertEqual(get("undo"), {"ok": True, "action": "undo"})       # (a link: one more step)
            self.assertEqual(self.color(), "#000003")
            get("off")
            self.assertEqual(self.words()[0], "From a link: All off")
            self.assertEqual(get("undo"), {"ok": True, "action": "undo"})
            self.assertTrue(self.m.any_on())
        finally:
            r.stop()

    def test_the_command_line_covers_the_whole_command(self):
        commandline.run(self.m, Command(preset="Warm white", brightness=20))
        self.assertEqual(len(self.words()), 3)
        self.m.undo()
        self.assertEqual(self.color(), "#000003")
        self.assertEqual(self.m.states["desk"].brightness, 50)


if __name__ == "__main__":
    unittest.main()
