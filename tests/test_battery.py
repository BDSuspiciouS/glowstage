"""On battery: go easy on the PC's lights (battery.py). The power status, the clock and the lights are stand-ins: nothing here asks
Windows how this PC is powered (except one test that only reads, on Windows) and nothing depends on this PC having a battery.
Nothing real is touched: a temp settings file, fake lights, no OpenRGB, Razer, SteelSeries or network, and no thread is started."""

import datetime
import itertools
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import battery, idledim, night, signals
from glowstage.api import Api
from glowstage.battery import POLL, BatteryEase, Power, parse_power
from glowstage.colors import rgb_to_hex
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.hotkeys import Hotkeys
from glowstage.idledim import STEPS, IdleDim
from glowstage.manager import DeviceManager, solid
from glowstage.netwatch import NetWatch
from glowstage.overview import ITEMS, automatic_overview
from glowstage.rainwatch import RainWatch
from glowstage.state import LightState

UI = Path(__file__).parent.parent / "glowstage" / "ui"
SRC = Path(__file__).parent.parent / "glowstage"

PLUGGED = Power(True, True, 80)
LOW = Power(True, False, 12)


def on_battery(percent=64):
    return Power(True, False, percent)


class FakeLight(Device):
    """A light that records what it is told to show."""

    def __init__(self, dev_id, group="pc"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True
        self.pixel_count = 10
        self.shown = []         # ("color", brightness) / ("off",) / ("stream",)

    def show_color(self, rgb, state):
        self.shown.append(("color", state.brightness, state.color))

    def power_off(self):
        self.shown.append(("off",))

    def begin_stream(self, state):
        self.shown.append(("stream",))

    def end_stream(self):
        pass

    def send_frame(self, colors):
        pass


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.keys, self.fan, self.lamp = FakeLight("keys"), FakeLight("fan"), FakeLight("lamp", "room")
        for d in (self.keys, self.fan, self.lamp):
            self.m._register(d)
        self.m.update(None, {"on": True, "mode": "color", "color": "#00ff00", "brightness": 100})
        self.m.update(["keys"], {"brightness": 60})
        self.m.update(["fan"], {"mode": "effect", "effect": "rainbow", "brightness": 80})
        self.power = PLUGGED
        self.asked = 0
        self.b = self.m.battery = BatteryEase(self.m, power=self.read, threaded=False)
        self.s = self.config["settings"]
        self.s.update({"battery_ease": True, "battery_level": 30, "battery_pause": True, "battery_low": 0})
        self.settle()
        self.b.check()
        self.settle()

    def tearDown(self):
        self.b.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def read(self):
        self.asked += 1
        if isinstance(self.power, Exception):
            raise self.power
        return self.power

    def settle(self):
        for w in list(self.m.workers.values()):
            if not hasattr(w, "busy"):
                continue
            for _ in range(300):
                if not w.busy:
                    break
                threading.Event().wait(0.01)

    def go(self, power):
        """The power status changes and is looked at."""
        self.power = power
        self.b.check()
        self.settle()

    def caps(self):
        return {d.id: d.cap for d in (self.keys, self.fan, self.lamp)}

    def saved(self):
        return json.dumps(self.config["states"], sort_keys=True)


class ReadingThePower(unittest.TestCase):
    def test_the_bytes_windows_gives(self):
        self.assertEqual(parse_power(1, 1, 80), Power(True, True, 80))
        self.assertEqual(parse_power(0, 1, 64), Power(True, False, 64))
        self.assertTrue(parse_power(0, 1, 64).on_battery)
        self.assertFalse(parse_power(1, 8, 64).on_battery)      # (charging: the charger is in)

    def test_no_battery_is_never_on_battery(self):
        p = parse_power(1, 128, 255)
        self.assertFalse(p.battery)
        self.assertFalse(p.on_battery)
        self.assertFalse(parse_power(0, 128, 255).on_battery)    # (even when the charger line says "offline": there is no battery)
        self.assertFalse(parse_power(255, 255, 255).battery)

    def test_an_unknown_percent_is_none_and_an_unknown_charger_is_plugged_in(self):
        self.assertIsNone(parse_power(0, 1, 255).percent)
        self.assertIsNone(parse_power(0, 1, 101).percent)
        self.assertEqual(parse_power(0, 1, 0).percent, 0)
        self.assertFalse(parse_power(255, 1, 50).on_battery)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_real_call_only_reads_and_answers(self):
        p = battery.read_power()
        self.assertIsInstance(p, Power)
        self.assertIn(p.percent is None or 0 <= p.percent <= 100, (True,))

    def test_a_power_status_that_cant_be_read_is_an_oserror(self):
        import ctypes
        real = ctypes.WinDLL if hasattr(ctypes, "WinDLL") else None
        ctypes.WinDLL = lambda name: (_ for _ in ()).throw(AttributeError("no kernel32 here"))
        try:
            with self.assertRaises(OSError):
                battery.read_power()
        finally:
            if real is not None:
                ctypes.WinDLL = real
            else:
                del ctypes.WinDLL


class OnBattery(Rig):
    def test_plugged_in_nothing_is_dimmed(self):
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})
        self.assertFalse(self.b.describe()["active"])

    def test_unplugged_the_pcs_lights_get_the_ceiling_and_the_rooms_do_not(self):
        self.go(on_battery())
        self.assertEqual(self.caps(), {"keys": 30, "fan": 30, "lamp": None})
        self.assertEqual(self.m.cap_for("keys"), 30)
        self.assertIsNone(self.m.cap_for("lamp"))

    def test_plugged_in_again_every_ceiling_goes(self):
        self.go(on_battery())
        self.go(PLUGGED)
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})
        self.assertFalse(self.fan.plain_only)

    def test_nothing_is_saved_and_nothing_is_changed_in_memory(self):
        before, states = self.saved(), {i: s.to_dict() for i, s in self.m.states.items()}
        self.go(on_battery())
        self.assertEqual(self.saved(), before)
        self.assertEqual({i: s.to_dict() for i, s in self.m.states.items()}, states)
        self.assertEqual(self.m.states["keys"].brightness, 60)
        self.assertEqual(self.m.states["fan"].mode, "effect")
        self.go(PLUGGED)
        self.assertEqual(self.saved(), before)

    def test_there_is_nothing_for_undo_to_undo(self):
        steps = list(self.m._steps)
        self.go(on_battery())
        self.go(PLUGGED)
        self.assertEqual(list(self.m._steps), steps)

    def test_the_light_shows_the_ceiling_and_comes_back_exactly(self):
        self.keys.shown.clear()
        self.go(on_battery())
        self.assertEqual(self.keys.shown[-1][:2], ("color", 30))        # (60% set, 30% shown)
        self.go(PLUGGED)
        self.assertEqual(self.keys.shown[-1][:2], ("color", 60))        # (exactly what it was set to)
        self.assertEqual(self.keys.shown[-1][2], "#00ff00")

    def test_a_light_set_lower_than_the_ceiling_keeps_its_own_brightness(self):
        self.m.update(["keys"], {"brightness": 20})
        self.settle()
        self.keys.shown.clear()
        self.go(on_battery())
        self.assertEqual(self.keys.shown[-1][:2], ("color", 20))

    def test_the_levels_offered(self):
        for level in (10, 50):
            self.s["battery_level"] = level
            self.b.changed()
            self.go(on_battery())
            self.assertEqual(self.keys.cap, level)
            self.go(PLUGGED)
        self.assertEqual(battery.LEVELS, (0, 10, 30, 50))

    def test_switched_off_it_does_nothing_on_battery(self):
        self.s["battery_ease"] = False
        self.go(on_battery())
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})

    def test_switching_it_off_while_on_battery_gives_the_lights_back_at_once(self):
        self.go(on_battery())
        self.s["battery_ease"] = False
        self.b.changed()
        self.settle()
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})
        self.assertEqual(self.asked, 2)          # (the look of setUp and the one of go(): none for the setting)

    def test_changing_the_level_while_on_battery_uses_it_at_once(self):
        self.go(on_battery())
        self.s["battery_level"] = 10
        self.b.changed()
        self.assertEqual(self.keys.cap, 10)

    def test_a_new_light_that_comes_while_on_battery_is_dimmed_too(self):
        self.go(on_battery())
        late = FakeLight("late")
        self.m._register(late)
        self.assertEqual(late.cap, 30)
        self.assertTrue(late.plain_only)

    def test_the_lights_are_given_back_when_glowstage_closes(self):
        self.go(on_battery())
        self.b.stop()
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})
        self.assertFalse(self.fan.plain_only)


class Off(Rig):
    """"Off" is a ceiling of nothing, and the light's own way of going off."""

    def setUp(self):
        super().setUp()
        self.s["battery_level"] = 0
        self.b.changed()

    def test_the_pcs_lights_go_off_and_the_rooms_do_not(self):
        self.go(on_battery())
        self.assertEqual(self.caps(), {"keys": 0, "fan": 0, "lamp": None})
        self.assertEqual(self.keys.shown[-1], ("off",))
        self.assertEqual(self.fan.shown[-1], ("off",))
        self.assertTrue(self.m.states["keys"].on)               # (the state is still on: nothing was switched off)
        self.assertEqual(self.m.states["keys"].brightness, 60)

    def test_they_come_back_on_as_they_were(self):
        self.go(on_battery())
        self.go(PLUGGED)
        self.assertEqual(self.keys.shown[-1][:2], ("color", 60))
        self.assertEqual(self.fan.shown[-1], ("stream",))

    def test_a_change_while_they_are_off_stays_off_until_the_charger_is_in(self):
        self.go(on_battery())
        self.m.update(["keys"], {"brightness": 90})
        self.settle()
        self.assertEqual(self.keys.shown[-1], ("off",))
        self.go(PLUGGED)
        self.assertEqual(self.keys.shown[-1][:2], ("color", 90))

    def test_the_engine_does_not_draw_on_a_light_that_is_off(self):
        self.fan.streaming = True
        self.assertIn(self.fan.id, [d.id for d, _ in self.m.stream_targets()])
        self.go(on_battery())
        self.fan.streaming = True       # (as if a frame were still on its way)
        self.assertNotIn(self.fan.id, [d.id for d, _ in self.m.stream_targets()])

    def test_the_worker_treats_a_ceiling_of_nothing_as_black(self):
        st = LightState.from_dict({"on": True, "mode": "color", "color": "#ffffff", "brightness": 100})
        self.assertEqual(solid(st, 0), (0, 0, 0))
        self.assertEqual(solid(st, None), (255, 255, 255))


class NoBatteryOrNoAnswer(Rig):
    def test_a_desktop_pc_never_dims_and_shows_nothing(self):
        self.go(Power(False, True, None))
        self.assertFalse(self.b.present())
        self.assertEqual(self.b.describe()["present"], False)
        self.assertEqual(self.b.summary(), "no battery")
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})

    def test_a_pc_without_a_battery_that_says_the_charger_is_out_is_not_dimmed(self):
        self.go(parse_power(0, 128, 255))
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})

    def test_an_unknown_percent_still_dims_because_the_charger_is_out(self):
        self.go(Power(True, False, None))
        self.assertEqual(self.keys.cap, 30)
        self.assertEqual(self.b.describe()["text"], "On battery")

    def test_windows_not_answering_counts_as_plugged_in(self):
        self.go(on_battery())
        self.go(OSError("no answer"))
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})
        self.assertFalse(self.b.present())

    def test_the_window_gets_the_battery_and_the_words(self):
        self.go(on_battery(64))
        d = self.b.describe()
        self.assertEqual((d["present"], d["onBattery"], d["percent"], d["text"], d["active"]), (True, True, 64, "On battery: 64%", True))
        self.go(Power(True, True, 64))
        self.assertEqual(self.b.describe()["text"], "Plugged in: 64%")

    def test_the_polling_is_calm(self):
        self.assertGreaterEqual(battery.POLL, 10)
        self.assertLessEqual(battery.POLL, 15)
        self.assertGreater(battery.POLL_NONE, battery.POLL)


class OnlyThePCsLightsThatAreYours(Rig):
    def test_a_light_you_leave_alone_keeps_everything(self):
        self.m.set_locked("keys", True)
        self.m.set_locked("fan", True)
        self.go(on_battery())
        self.assertEqual(self.caps(), {"keys": None, "fan": None, "lamp": None})
        self.assertFalse(self.fan.plain_only)

    def test_locking_a_light_while_on_battery_lifts_it_and_unlocking_puts_it_back(self):
        self.go(on_battery())
        self.assertEqual(self.keys.cap, 30)
        self.m.set_locked("keys", True)
        self.assertIsNone(self.keys.cap)
        self.m.set_locked("keys", False)
        self.assertEqual(self.keys.cap, 30)
        self.assertTrue(self.fan.plain_only)

    def test_the_light_ok_to_wake_holds_is_left_alone(self):
        self.m.oktowake.held_ids = lambda: {"keys"}
        self.go(on_battery())
        self.assertIsNone(self.keys.cap)
        self.assertEqual(self.fan.cap, 30)

    def test_a_group_of_room_lights_is_never_touched(self):
        self.go(Power(True, False, 5))
        self.assertIsNone(self.lamp.cap)
        self.assertFalse(self.lamp.plain_only)


class PausingMovingLooks(Rig):
    def test_an_effect_shows_as_its_plain_color_and_is_not_streamed(self):
        self.fan.shown.clear()
        self.go(on_battery())
        self.assertTrue(self.fan.plain_only)
        self.assertEqual(self.fan.shown[-1][0], "color")
        self.assertNotIn(("stream",), self.fan.shown)
        self.assertEqual(self.m.states["fan"].mode, "effect")           # (the look is still the effect)
        self.assertEqual(self.fan.shown[-1][2], self.m.states["fan"].color)
        self.fan.streaming = True
        self.assertNotIn(self.fan.id, [d.id for d, _ in self.m.stream_targets()])

    def test_the_effect_moves_again_when_the_charger_is_in(self):
        self.go(on_battery())
        self.go(PLUGGED)
        self.assertFalse(self.fan.plain_only)
        self.assertEqual(self.fan.shown[-1], ("stream",))
        self.assertEqual(self.m.states["fan"].effect, "rainbow")

    def test_painted_keys_stay_painted(self):
        # (set straight in: this fake isn't a per-key keyboard, so the window wouldn't offer the look)
        self.m.states["keys"] = self.m.states["keys"].patched({"mode": "effect", "effect": "my_keyboard"})
        self.go(on_battery())
        st = self.m.states["keys"]
        self.assertFalse(st.moves)                          # (a painting holds still: nothing to pause)
        self.assertIs(st.plain(), st)
        self.keys.streaming = True
        self.keys.pixel_count = self.keys.pixel_count or 4
        self.assertIn(self.keys.id, [d.id for d, _ in self.m.stream_targets()])

    def test_a_color_that_pulses_with_the_music_holds_still_too(self):
        self.m.update(["keys"], {"pulse": 40})
        self.settle()
        self.go(on_battery())
        self.assertEqual(self.keys.shown[-1][0], "color")
        self.assertEqual(self.m.states["keys"].pulse, 40)

    def test_a_new_effect_chosen_while_on_battery_is_paused_as_well(self):
        self.go(on_battery())
        self.fan.shown.clear()
        self.m.update(["fan"], {"effect": "fire"})
        self.settle()
        self.assertEqual(self.fan.shown[-1][0], "color")
        self.assertNotIn(("stream",), self.fan.shown)

    def test_pausing_can_be_switched_off_and_only_dims(self):
        self.s["battery_pause"] = False
        self.b.changed()
        self.go(on_battery())
        self.assertFalse(self.fan.plain_only)
        self.assertEqual(self.fan.cap, 30)
        self.assertIn(("stream",), self.fan.shown)

    def test_the_room_keeps_moving(self):
        self.m.update(["lamp"], {"mode": "effect", "effect": "rainbow"})
        self.settle()
        self.lamp.shown.clear()
        self.go(on_battery())
        self.assertFalse(self.lamp.plain_only)

    def test_the_plain_look_of_a_state_is_its_own_color(self):
        st = LightState.from_dict({"on": True, "mode": "effect", "effect": "fire", "color": "#123456", "pulse": 30})
        plain = st.plain()
        self.assertEqual((plain.mode, plain.color, plain.pulse), ("color", "#123456", 0))
        steady = LightState.from_dict({"on": True, "mode": "color"})
        self.assertIs(steady.plain(), steady)
        off = LightState.from_dict({"on": False, "mode": "effect"})
        self.assertIs(off.plain(), off)


class Signals(Rig):
    """"Why did my lights change?": signals, one for the start and one for the end."""

    def notes(self):
        return [c for c in self.m._changes if c.get("by") == "Battery"]

    def test_unplugged_and_plugged_in_are_told_once_each(self):
        self.go(on_battery())
        self.go(on_battery(60))
        self.go(PLUGGED)
        words = [(c["what"], c.get("kind")) for c in self.notes()]
        self.assertEqual(words, [("On battery: the PC's lights dimmed to 30% and moving looks paused", "signal"),
                                 ("Charging: the PC's lights are back", "signal")])
        self.assertEqual(sorted(self.notes()[0]["lights"]), ["fan", "keys"])

    def test_off_and_without_pausing_say_so(self):
        self.s["battery_level"] = 0
        self.s["battery_pause"] = False
        self.b.changed()
        self.go(on_battery())
        self.assertEqual(self.notes()[0]["what"], "On battery: the PC's lights are off")
        self.go(PLUGGED)
        self.s["battery_level"] = 10
        self.b.changed()
        self.go(on_battery())
        self.assertEqual(self.notes()[-1]["what"], "On battery: the PC's lights dimmed to 10%")

    def test_nothing_is_told_when_nothing_changed(self):
        self.go(PLUGGED)
        self.go(PLUGGED)
        self.assertEqual(self.notes(), [])

    def test_they_are_no_undo_step_and_not_a_change(self):
        self.go(on_battery())
        steps = list(self.m._steps)
        self.go(on_battery())
        self.go(PLUGGED)
        self.assertTrue(self.notes() and all(c.get("kind") == "signal" for c in self.notes()))
        self.assertEqual(list(self.m._steps), steps)


class LowBattery(Rig):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.m.workers["keys"] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st), busy=False)
        self.s.update({"battery_low": 15})

    def notes(self):
        return [c["what"] for c in self.m._changes if c.get("by") == "Battery"]

    def test_below_the_percentage_the_first_pc_light_turns_a_dim_amber(self):
        self.go(LOW)
        self.assertEqual(self.b.painted, "keys")
        self.assertEqual(self.sent[-1].color, rgb_to_hex(signals.rgb("battery")))
        self.assertEqual(self.sent[-1].color, "#ff9600")
        self.assertEqual(self.sent[-1].mode, "color")
        self.assertLessEqual(self.sent[-1].brightness, 30)
        self.assertEqual(self.sent[-1].pulse, 0)

    def test_at_or_above_it_nothing_shows(self):
        for pct in (15, 16, 50):
            self.go(on_battery(pct))
            self.assertIsNone(self.b.painted, pct)

    def test_the_percentages_offered(self):
        self.assertEqual(battery.WARN_AT, (10, 15, 20))
        for at, pct, shown in ((10, 9, True), (10, 10, False), (20, 19, True), (20, 20, False)):
            self.s["battery_low"] = at
            self.b.changed()
            self.go(on_battery(pct))
            self.assertEqual(self.b.painted == "keys", shown, (at, pct))
            self.go(PLUGGED)

    def test_the_charger_going_in_gives_the_light_its_own_look_back(self):
        self.go(LOW)
        self.sent.clear()
        self.go(PLUGGED)
        self.assertIsNone(self.b.painted)
        self.assertEqual(self.sent[-1], self.m.states["keys"])
        self.assertIn("Battery warning is over", self.notes())

    def test_it_works_without_the_dimming(self):
        self.s["battery_ease"] = False
        self.go(LOW)
        self.assertEqual(self.b.painted, "keys")
        self.assertIsNone(self.keys.cap)

    def test_an_unknown_percent_never_warns(self):
        self.go(Power(True, False, None))
        self.assertIsNone(self.b.painted)

    def test_a_desktop_never_warns(self):
        self.go(Power(False, True, None))
        self.assertIsNone(self.b.painted)

    def test_a_light_you_pick_is_the_one(self):
        self.s["battery_low_light"] = "fan"
        self.go(LOW)
        self.assertEqual(self.b.painted, "fan")

    def test_a_light_that_isnt_there_falls_back_to_the_first_pc_light(self):
        self.s["battery_low_light"] = "gone"
        self.assertEqual(self.b.light_id(), "keys")

    def test_the_room_is_never_chosen_for_it_by_default(self):
        self.assertEqual(self.b.light_id(), "keys")
        self.m.set_locked("keys", True)
        self.assertEqual(self.b.light_id(), "fan")

    def test_a_light_that_is_off_stays_off(self):
        self.m.update(["keys"], {"on": False})
        self.go(LOW)
        self.assertIsNone(self.b.painted)
        self.assertEqual([s for s in self.sent if s.mode == "color" and s.color == "#ff9600"], [])

    def test_a_light_that_is_off_line_waits(self):
        self.keys.online = False
        self.go(LOW)
        self.assertIsNone(self.b.painted)

    def test_a_change_made_to_the_light_meanwhile_is_what_shows(self):
        self.go(LOW)
        self.m.states["keys"] = self.m.states["keys"].patched({"brightness": 40})
        self.go(LOW)
        self.assertIsNone(self.b.painted)
        self.go(LOW)
        self.assertIsNone(self.b.painted)           # (not taken back this time)
        self.go(PLUGGED)
        self.go(LOW)
        self.assertEqual(self.b.painted, "keys")    # (the next time the battery gets low it is)

    def test_the_light_keeps_its_own_brightness_for_the_amber_while_the_rest_is_off(self):
        self.s["battery_level"] = 0
        self.b.changed()
        self.go(LOW)
        self.assertEqual(self.keys.cap, None)       # (the warning light is exempt from the ceiling)
        self.assertEqual(self.fan.cap, 0)
        self.go(on_battery(50))                     # (the warning is over: it goes off like the others)
        self.assertEqual(self.keys.cap, 0)

    def test_the_effects_engine_leaves_the_light_alone_while_it_shows_the_amber(self):
        self.s["battery_pause"] = False
        self.m.update(["keys"], {"mode": "effect", "effect": "rainbow"})
        self.keys.streaming = True
        self.assertIn("keys", [d.id for d, _ in self.m.stream_targets()])
        self.go(LOW)
        self.assertNotIn("keys", [d.id for d, _ in self.m.stream_targets()])

    def test_it_is_told_in_why_did_my_lights_change(self):
        self.go(LOW)
        self.assertIn("Battery is low: showing it on keys", self.notes())
        self.go(PLUGGED)
        self.assertEqual(self.notes()[-1], "Battery warning is over")

    def test_it_comes_back_with_the_light_that_came_back_online(self):
        self.go(LOW)
        self.keys.online = False
        self.sent.clear()
        self.keys.online = True
        self.m._applied.add("keys")
        self.m._came_online(self.keys)
        self.assertEqual(self.sent[-1].color, "#ff9600")

    def test_the_color_does_not_change_with_the_color_blind_setting(self):
        self.s["colorblind_signals"] = True
        self.go(LOW)
        self.assertEqual(self.sent[-1].color, "#ff9600")


class TogetherWithTheOtherOverlays(unittest.TestCase):
    """The muted microphone, no internet, rain on the way and a low battery can all want one light. In front: mute, then no
    internet, then rain, then the battery; the ones behind wait without sending anything and are shown the moment the one in
    front lets go. Every order of starting, and every order of ending, is tried, and the light is always what the one in
    front says."""

    RED, ORANGE, BLUE, AMBER, OWN = "#ff0000", "#ff2800", "#4682ff", "#ff9600", "#00ff00"
    NAMES = ("mute", "net", "rain", "battery")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = m = DeviceManager(self.config)
        self.light = FakeLight("keys")
        m._register(self.light)
        self.sent = []
        m.workers["keys"] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st), busy=False)
        m._applied.add("keys")
        m.states["keys"] = LightState.from_dict({"on": True, "mode": "color", "color": self.OWN, "brightness": 100})
        self.now = 1000.0
        self.net_up = True
        self.rain_now = False
        self.power = PLUGGED
        s = self.config["settings"]
        s.update(mic_mute_light="", net_watch=True, net_watch_light="keys", rain_watch=True, rain_watch_light="keys", battery_low=15,
                 battery_ease=False)
        self.net = m.netwatch = NetWatch(m, connectivity=lambda: 0x40 if self.net_up else 0x10, clock=lambda: self.now, threaded=False)
        self.rain = m.rainwatch = RainWatch(m, fetch=lambda url: {}, place=lambda: (0.0, 0.0), clock=lambda: self.now, wall=lambda: 5000.0, threaded=False)
        self.batt = m.battery = BatteryEase(m, power=lambda: self.power, threaded=False)
        self.muted = False
        m.micmute.mic = SimpleNamespace(muted=lambda: self.muted)

    def tearDown(self):
        for part in (self.net, self.rain, self.batt):
            part.stop()
        self.m.micmute.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def painted(self):
        m = self.m
        return {"mute": m.micmute.painted == "keys", "net": self.net.painted == "keys", "rain": self.rain.painted == "keys",
                "battery": self.batt.painted == "keys"}

    def look(self):
        """What every part does at its next look."""
        self.now += 6
        if not self.net_up:
            self.net.poll()
        else:
            self.net.poll()
        self.rain.state = "now" if self.rain_now else "dry"
        self.rain._settle()
        self.batt.check()

    def start(self, which):
        if which == "mute":
            self.muted = True
            self.config["settings"]["mic_mute_light"] = "keys"
            self.m.micmute._show(True)
        elif which == "net":
            self.net_up = False
            self.net.poll()
            self.now += 25
            self.net.poll()
        elif which == "rain":
            self.rain_now = True
            self.rain.state = "now"
            self.rain._settle()
        else:
            self.power = LOW
            self.batt.check()
        self.look()

    def end(self, which):
        if which == "mute":
            self.muted = False
            self.m.micmute._show(False)
            self.config["settings"]["mic_mute_light"] = ""
        elif which == "net":
            self.net_up = True
            self.net.poll()
        elif which == "rain":
            self.rain_now = False
            self.rain.state = "dry"
            self.rain._settle()
        else:
            self.power = PLUGGED
            self.batt.check()
        self.look()

    def expected(self, active):
        for name, color in zip(self.NAMES, (self.RED, self.ORANGE, self.BLUE, self.AMBER)):
            if name in active:
                return color
        return self.OWN

    def shows(self):
        """What the light was last told to show."""
        return self.sent[-1].color if self.sent else self.OWN

    def effective(self):
        return self.m.micmute.effective("keys", self.m.states["keys"]).color

    def test_every_order_of_starting_and_of_ending_shows_the_one_in_front(self):
        runs = 0
        for starts in itertools.permutations(self.NAMES):
            for ends in itertools.permutations(self.NAMES):
                with self.subTest(starts=starts, ends=ends):
                    self.tearDown()
                    self.setUp()
                    active = set()
                    for which in starts:
                        self.start(which)
                        active = {n for n, on in self.painted().items() if on}
                        self.assertEqual(self.shows(), self.expected(active), (starts, "after starting", which, self.painted()))
                        self.assertEqual(self.effective(), self.expected(active), (starts, "effective", which))
                    self.assertTrue(self.painted()["mute"] and self.painted()["battery"], starts)   # (net may have been refused: the mute held the light first)
                    for which in ends:
                        self.end(which)
                        active = {n for n, on in self.painted().items() if on}
                        self.assertEqual(self.shows(), self.expected(active), (ends, "after ending", which, self.painted()))
                        self.assertEqual(self.effective(), self.expected(active), (ends, "effective after ending", which))
                    self.assertEqual(self.shows(), self.OWN)
                    self.assertEqual(self.effective(), self.OWN)
                    runs += 1
        self.assertEqual(runs, 24 * 24)

    def test_every_combination_of_two_to_four_shows_the_one_in_front(self):
        for n in (2, 3, 4):
            for combo in itertools.combinations(self.NAMES, n):
                with self.subTest(combo=combo):
                    self.tearDown()
                    self.setUp()
                    for which in reversed(combo):       # (the one in front starts last)
                        self.start(which)
                    self.assertEqual(self.shows(), self.expected(set(combo)), combo)
                    for which in combo:                 # (the one in front ends first)
                        self.end(which)
                    self.assertEqual(self.shows(), self.OWN)

    def test_the_battery_waits_behind_rain_and_is_shown_the_moment_rain_is_over(self):
        self.start("rain")
        self.start("battery")
        self.assertEqual(self.shows(), self.BLUE)
        self.assertTrue(self.painted()["battery"])      # (painted while covered: it only waits)
        self.end("rain")
        self.assertEqual(self.shows(), self.AMBER)
        self.assertNotEqual(self.shows(), self.OWN)

    def test_the_chain_ends_in_the_light_own_state_when_nothing_is_shown(self):
        st = self.m.states["keys"]
        self.assertIs(self.m.micmute.effective("keys", st), st)
        self.assertIs(self.m.netwatch.effective("keys", st), st)
        self.assertIs(self.m.rainwatch.effective("keys", st), st)
        self.assertIs(self.batt.effective("keys", st), st)

    def test_a_light_that_is_not_the_one_is_not_touched(self):
        other = FakeLight("other")
        self.m._register(other)
        st = LightState.from_dict({"on": True, "mode": "color", "color": self.OWN})
        self.start("battery")
        self.assertIs(self.m.micmute.effective("other", st), st)

    def test_the_effects_engine_skips_a_light_with_any_of_them(self):
        self.m.states["keys"] = self.m.states["keys"].patched({"mode": "effect", "effect": "rainbow"})
        self.light.streaming = True
        for which in self.NAMES:
            self.tearDown()
            self.setUp()
            self.m.states["keys"] = self.m.states["keys"].patched({"mode": "effect", "effect": "rainbow"})
            self.light.streaming = True
            self.assertIn("keys", [d.id for d, _ in self.m.stream_targets()])
            self.start(which)
            self.assertNotIn("keys", [d.id for d, _ in self.m.stream_targets()], which)

    def test_a_program_pulse_does_not_go_over_the_battery_light(self):
        from glowstage import attention
        self.start("battery")
        self.assertTrue(attention._shows_something(self.m, "keys"))

    def test_the_idle_dim_leaves_the_light_that_shows_the_amber_as_it_is(self):
        self.start("battery")
        dim = IdleDim(self.m, clock=lambda: 0.0, idle=lambda: 0.0)
        self.assertTrue(dim._covered("keys"))


class TheLowestCeilingWins(Rig):
    def test_night_limit_and_battery_together(self):
        self.go(on_battery())
        self.m.night.applied = 20
        self.assertEqual(self.m.cap_for("keys"), 20)
        self.m.night.applied = 50
        self.assertEqual(self.m.cap_for("keys"), 30)
        self.m.night.applied = None
        self.assertEqual(self.m.cap_for("keys"), 30)
        self.assertIsNone(self.m.cap_for("lamp"))

    def test_the_night_limit_looking_again_keeps_the_battery_ceiling(self):
        self.go(on_battery())
        self.m.night.applied = None
        self.m.night.tick = None        # (its own tick isn't run here: this is what fit() gives a new light)
        self.m.night.fit(self.keys)
        self.assertEqual(self.keys.cap, 30)

    def test_idle_dim_and_battery_together(self):
        d = self.m.idledim = IdleDim(self.m, clock=lambda: 0.0, idle=lambda: 0.0)
        self.go(on_battery())
        d._lights = {"keys": {"base": 60, "touch": 0}}
        d._step, d._level = STEPS, 20            # (20% of 60 is 12)
        self.assertEqual(d.cap_for("keys"), 12)
        self.assertEqual(self.m.cap_for("keys"), 12)
        d._level = 50                           # (50% of 60 is 30: the same as the battery's)
        self.assertEqual(self.m.cap_for("keys"), 30)
        d._lights["keys"]["base"] = 100         # (50 against 30: the battery's is lower)
        self.assertEqual(d.cap_for("keys"), 50)
        self.assertEqual(self.m.cap_for("keys"), 30)

    def test_all_three_together_the_lowest_wins(self):
        d = self.m.idledim = IdleDim(self.m, clock=lambda: 0.0, idle=lambda: 0.0)
        self.go(on_battery())
        self.m.night.applied = 25
        d._lights = {"keys": {"base": 100, "touch": 0}}
        d._step, d._level = STEPS, 10
        self.assertEqual(self.m.cap_for("keys"), 10)
        d._lights.clear()
        self.assertEqual(self.m.cap_for("keys"), 25)

    def test_off_wins_over_everything(self):
        self.s["battery_level"] = 0
        self.b.changed()
        self.go(on_battery())
        self.m.night.applied = 20
        self.assertEqual(self.m.cap_for("keys"), 0)

    def test_idle_dim_leaves_a_light_that_is_off_for_the_battery_alone(self):
        self.s["battery_level"] = 0
        self.b.changed()
        self.go(on_battery())
        d = IdleDim(self.m, clock=lambda: 0.0, idle=lambda: 0.0)
        self.assertEqual(d._eligible("pc"), {})

    def test_idle_dim_goes_down_from_the_battery_ceiling(self):
        self.go(on_battery())
        d = IdleDim(self.m, clock=lambda: 0.0, idle=lambda: 0.0)
        self.assertEqual(d._eligible("pc")["keys"], 30)         # (60% set, 30% shown now: a share of that)


class Settings(Rig):
    def test_the_defaults(self):
        from glowstage.config import DEFAULTS
        d = DEFAULTS["settings"]
        self.assertEqual((d["battery_ease"], d["battery_level"], d["battery_pause"], d["battery_low"], d["battery_low_light"]),
                         (False, 30, True, 0, ""))
        for key in battery.KEYS:
            self.assertIn(key, d)

    def test_damaged_values_are_the_defaults(self):
        for bad in ("x", None, 7, {"a": 1}, 100, -1):
            self.s["battery_level"] = bad
            self.s["battery_low"] = bad
            self.assertEqual(self.b.level(), 30, bad)
            self.assertEqual(self.b.low_at(), 0, bad)
        self.s["battery_ease"] = "yes"
        self.assertFalse(self.b.enabled())
        self.s["battery_pause"] = "no"
        self.assertTrue(self.b.pausing())

    def test_check_accepts_only_what_is_offered(self):
        self.assertEqual(battery.check("battery_ease", True), True)
        self.assertEqual(battery.check("battery_ease", 0), False)
        for value, saved in (("0", 0), (0, 0), ("10", 10), (30, 30), ("50", 50)):
            self.assertEqual(battery.check("battery_level", value), saved)
        for bad in (5, 15, "x", None, True, 100, 2.5):
            with self.assertRaises(ValueError, msg=bad):
                battery.check("battery_level", bad)
        for value, saved in (("0", 0), (0, 0), ("", 0), (None, 0), ("10", 10), (15, 15), ("20", 20)):
            self.assertEqual(battery.check("battery_low", value), saved)
        for bad in (5, 25, "x", True, 100):
            with self.assertRaises(ValueError, msg=bad):
                battery.check("battery_low", bad)

    def test_the_window_saves_through_set_setting_and_it_is_used_at_once(self):
        api = Api(SimpleNamespace(config=self.config, manager=self.m, hotkeys=Hotkeys(self.m)))
        self.go(on_battery())
        for key, value, saved in (("battery_level", "10", 10), ("battery_level", "0", 0), ("battery_pause", False, False),
                                  ("battery_low", "15", 15), ("battery_low_light", "keys", "keys"), ("battery_low_light", "", ""),
                                  ("battery_ease", False, False)):
            got = api.set_setting(key, value)
            self.assertTrue(got["ok"], (key, got))
            self.assertEqual(self.s[key], saved)
        self.assertIsNone(self.keys.cap)          # (switched off at the end: the lights are given back at once)
        for key, value in (("battery_level", "15"), ("battery_level", "banana"), ("battery_low", 12), ("battery_low_light", "no such light")):
            before = self.s[key]
            got = api.set_setting(key, value)
            self.assertFalse(got["ok"], (key, value))
            self.assertEqual(self.s[key], before)

    def test_the_summary_for_the_report(self):
        self.assertIn("30%", self.b.summary())
        self.s["battery_ease"] = False
        self.assertTrue(self.b.summary().startswith("off"))


class Overview(Rig):
    def one(self):
        return [i for i in automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12, 0)) if i["id"] == "battery"]

    def test_it_is_in_the_list_with_the_persons_own_values(self):
        self.go(PLUGGED)
        got = self.one()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "Go easy on battery")
        self.assertEqual(got[0]["go"], "battery")
        self.assertEqual(got[0]["detail"], "While the laptop runs on battery, the PC's lights dim to 30% and moving looks hold still; the charger brings everything back.")
        self.s.update({"battery_level": 0, "battery_pause": False, "battery_low": 15})
        self.assertIn("the PC's lights go off;", self.one()[0]["detail"])
        self.assertNotIn("moving looks", self.one()[0]["detail"])
        self.assertIn("keys turns a dim amber when the battery is below 15%", self.one()[0]["detail"])

    def test_the_warning_alone_is_listed_too(self):
        self.s.update({"battery_ease": False, "battery_low": 20})
        self.assertEqual(self.one()[0]["detail"], "Keys turns a dim amber when the battery is below 20%.")

    def test_off_is_not_in_the_list(self):
        self.s.update({"battery_ease": False, "battery_low": 0})
        self.assertEqual(self.one(), [])

    def test_a_pc_without_a_battery_has_nothing_to_list(self):
        self.go(Power(False, True, None))
        self.assertEqual(self.one(), [])

    def test_the_item_is_in_the_order_after_dim_when_idle(self):
        names = [f.__name__ for f in ITEMS]
        self.assertEqual(names.index("on_battery"), names.index("idle_dim") + 1)


class TheTrayAndTheReport(Rig):
    def test_the_tray_says_it_while_the_lights_are_eased(self):
        from glowstage.tray import tray_lines
        self.go(on_battery())
        self.assertIn("On battery: PC lights at most 30%", tray_lines(self.m))
        self.s["battery_level"] = 0
        self.b.changed()
        self.assertIn("On battery: PC lights off", tray_lines(self.m))
        self.go(PLUGGED)
        self.assertFalse([l for l in tray_lines(self.m) if "On battery" in l])


class TheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.setup = (UI / "setup.js").read_text(encoding="utf-8")
        cls.commands = (UI / "commands.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.part = cls.setup[cls.setup.index("function batteryRows"):cls.setup.index("/* \"Pulse when a program wants your attention\"")]

    def test_setup_has_the_rows_in_automatic_under_away_or_idle(self):
        auto = self.setup[self.setup.index("function automaticSection"):self.setup.index("function batteryRows")]
        self.assertLess(auto.index("...idleDimRows(pick)"), auto.index("...batteryRows()"))
        self.assertLess(auto.index("...batteryRows()"), auto.index("obsLooks(pick)"))
        self.assertGreater(auto.index("...batteryRows()"), auto.index("When you're away or idle"))

    def test_a_pc_without_a_battery_does_not_show_the_rows(self):
        self.assertIn("if (!b.present) return [];", self.part)

    def test_the_row_the_words_and_the_choices(self):
        self.assertIn("On battery: go easy on the PC's lights", self.part)
        self.assertIn('"battery"', self.part)
        self.assertIn('[[ "0", "Off" ], ...[10, 30, 50]', self.part)
        self.assertIn('[10, 15, 20]', self.part)
        self.assertIn('"Don\'t warn"', self.part)
        self.assertIn('"The first PC light"', self.part)
        self.assertIn('d.group === "pc"', self.part)
        self.assertEqual(battery.WARN_AT, (10, 15, 20))
        self.assertEqual(battery.LEVELS, (0, 10, 30, 50))

    def test_the_other_rows_show_only_once_it_is_on_and_they_save_through_set_setting(self):
        self.assertIn("if (s.battery_ease) {", self.part)
        for key in battery.KEYS:
            self.assertIn(f'"{key}"', self.part)
        self.assertIn('callRaw("set_setting", key, value)', self.part)
        self.assertIn("toast((r && r.error)", self.part)

    def test_the_window_gets_the_battery_and_a_change_of_it_redraws_setup(self):
        self.assertIn("battery: [\"present\"]", self.setup)
        self.assertIn('"battery": self._m.battery.describe()', (SRC / "api.py").read_text(encoding="utf-8").replace("\"battery\": self._m", "\"battery\": self._m"))

    def test_ctrl_k_finds_it(self):
        self.assertIn('go: "battery"', self.commands)
        around = self.commands[self.commands.index('go: "battery"') - 120:self.commands.index('go: "battery"')]
        self.assertIn("On battery: go easy on the PC's lights", around)
        self.assertIn('where: "Setup · Automatic"', around)

    def test_the_row_has_its_find_mark(self):
        self.assertIn('), "battery")];', self.part)
        self.assertIn("function mark(el, key)", self.setup)

    def test_the_preview_has_the_flags_and_the_list_item(self):
        self.assertIn("/[?&]battery\\b/", self.mock)
        self.assertIn("/[?&]battery=low/", self.mock)
        self.assertIn('add("battery", "Go easy on battery"', self.mock)
        self.assertIn("batteryMock()", self.mock)
        self.assertIn('k === "battery_level"', self.mock)

    def test_the_words_are_plain_english_without_exclamation_marks(self):
        for text in (self.part, (SRC / "battery.py").read_text(encoding="utf-8")):
            self.assertNotRegex(text, r"[A-Za-z.]!")
        for word in ("colour",):        # (US spelling in the window, like the rest)
            self.assertNotIn(word, self.part)
            self.assertNotIn(word, (SRC / "battery.py").read_text(encoding="utf-8"))


class BalanceWindowOnBattery(Rig):
    """The white (or the test colors) the Balance window shows on a PC light is what you are matching by eye: a ceiling
    would hide it, as with Find a light and as the dim for being idle already leaves it alone."""

    def test_the_white_keeps_its_brightness_and_the_ceiling_comes_back_after_it(self):
        self.go(on_battery())
        self.assertEqual(self.keys.cap, 30)
        self.b._wake.clear()
        self.m.show_white("keys", True)
        self.assertTrue(self.b._wake.is_set())              # (the thread that looks is woken at once: it doesn't wait for its next look)
        self.b.check()
        self.settle()
        self.assertIsNone(self.keys.cap)
        self.assertEqual(self.fan.cap, 30)                  # (the other lights keep theirs)
        self.assertEqual(self.keys.shown[-1][1:], (60, "#ffffff"))      # (the white at the light's own brightness)
        self.b._wake.clear()
        self.m.show_white("keys", False)
        self.assertTrue(self.b._wake.is_set())
        self.b.check()
        self.settle()
        self.assertEqual(self.keys.cap, 30)

    def test_the_test_colors_keep_their_brightness_too(self):
        self.go(on_battery())
        self.b._wake.clear()
        self.m.color_test("keys", True)
        try:
            for _ in range(300):
                if "keys" in self.m._white:
                    break
                threading.Event().wait(0.01)
            self.assertIn("keys", self.m._white)
            self.assertTrue(self.b._wake.is_set())
            self.b.check()
            self.assertIsNone(self.keys.cap)
        finally:
            self.b._wake.clear()
            self.m.color_test("keys", False)
        self.assertNotIn("keys", self.m._white)
        self.assertTrue(self.b._wake.is_set())
        self.b.check()
        self.assertEqual(self.keys.cap, 30)

    def test_a_light_that_shows_nothing_of_the_kind_keeps_its_ceiling(self):
        self.go(on_battery())
        self.m.show_white("fan", True)
        self.b.check()
        self.assertEqual(self.keys.cap, 30)
        self.m.show_white("fan", False)


class FindALightOnBattery(Rig):
    """Find a light flashes a PC light white: its ceiling (or being off) must not hide that flash."""

    def test_the_flash_looks_again_at_once_and_the_ceiling_comes_back_after_it(self):
        self.s["battery_level"] = 0
        self.b.changed()
        self.go(on_battery())
        self.assertEqual(self.keys.cap, 0)
        flash = type(self.m)._flash
        self.m._flash = lambda dev_id, seconds: None        # (the flashing itself isn't run here)
        self.b._wake.clear()
        self.m.identify("keys")
        self.assertTrue(self.b._wake.is_set())              # (the thread that looks is woken at once: it doesn't wait for its next look)
        self.b.check()
        self.assertIsNone(self.keys.cap)                    # (a flash on a light that is off would show nothing)
        self.assertEqual(self.fan.cap, 0)                   # (the others stay off)
        self.b._wake.clear()
        flash(self.m, "keys", 0)                            # (the flash is over)
        self.assertNotIn("keys", self.m._identifying)
        self.assertTrue(self.b._wake.is_set())
        self.b.check()
        self.assertEqual(self.keys.cap, 0)


class ShuttingDown(Rig):
    """Windows is shutting down: the PC's lights were switched off for it, and closing the app mustn't light them again."""

    def test_closing_after_the_shutdown_lights_nothing(self):
        self.go(on_battery())
        self.assertEqual(self.keys.cap, 30)
        self.m.lights_off_now(pc=True, room=False)
        self.assertIn(("off",), self.keys.shown)
        self.settle()
        seen = {d.id: len(d.shown) for d in (self.keys, self.fan)}
        self.b.stop()
        self.settle()
        self.assertEqual({d.id: len(d.shown) for d in (self.keys, self.fan)}, seen)
        self.assertIsNone(self.b.applied)

    def test_the_parts_that_hold_a_light_give_it_back_to_nobody_while_windows_shuts_down(self):
        # (the muted microphone, busy, no internet, rain and a pulse each send "its own state again" as they stop: after the
        # shutdown switched the PC's lights off, that would light them again while the PC closes)
        self.m.micmute.painted = "keys"
        self.m.lights_off_now(pc=True, room=False)
        self.settle()
        self.assertEqual(self.keys.shown[-1], ("off",))
        seen = {d.id: len(d.shown) for d in (self.keys, self.fan)}
        self.m.stop()
        self.settle()
        self.assertEqual({d.id: len(d.shown) for d in (self.keys, self.fan)}, seen)
        self.assertEqual(self.keys.shown[-1], ("off",))

    def test_a_worker_that_was_stopped_takes_nothing_more(self):
        self.go(on_battery())
        worker = self.m.workers["keys"]
        worker.stop()
        before = len(self.keys.shown)
        worker.submit(self.m.states["keys"], instant=True)
        self.settle()
        self.assertEqual(len(self.keys.shown), before)

    def test_a_shutdown_that_was_called_off_lets_the_lights_come_back_as_before(self):
        self.go(on_battery())
        self.m.lights_off_now(pc=True, room=False)
        self.assertTrue(self.m.lights_off_for_shutdown)
        self.m.resume_after_shutdown_called_off()
        self.assertFalse(self.m.lights_off_for_shutdown)
        self.settle()
        before = len(self.keys.shown)
        self.b.stop()                                       # (a normal close later: the lights get their own brightness back)
        self.settle()
        self.assertGreater(len(self.keys.shown), before)


class Wiring(unittest.TestCase):
    def test_the_manager_runs_and_stops_it_and_asks_it_for_the_ceiling(self):
        manager = (SRC / "manager.py").read_text(encoding="utf-8")
        self.assertIn('"battery"', manager[manager.index("def start(self)"):manager.index("def _discover_direct")])
        self.assertIn("self.battery.stop", manager[manager.index("    def stop(self)"):])     # (in stop()'s list of parts, each stopped on its own)
        self.assertIn("self.battery.cap_for(dev_id)", manager)
        self.assertIn("self.battery.fit(dev)", manager)
        self.assertIn("self.battery.repaint(dev.id)", manager)
        self.assertIn("self.battery.painted", manager)

    def test_the_chain_of_overlays_asks_the_battery_after_rain(self):
        rain = (SRC / "rainwatch.py").read_text(encoding="utf-8")
        self.assertIn("low.effective(dev_id, st)", rain)
        net = (SRC / "netwatch.py").read_text(encoding="utf-8")
        self.assertIn("low.held(dev_id, st)", net)

    def test_windows_power_news_reaches_it(self):
        win = (SRC / "winutil.py").read_text(encoding="utf-8")
        self.assertIn("PBT_APMPOWERSTATUSCHANGE = 0xA", win)
        self.assertIn("on_power()", win)
        app = (SRC / "app.py").read_text(encoding="utf-8")
        self.assertIn("self.manager.battery.power_changed", app)

    def test_the_power_message_only_wakes_the_thread_that_looks(self):
        b = BatteryEase(SimpleNamespace(config={"settings": {}}), power=lambda: PLUGGED, threaded=False)
        b._wake.clear()
        b.power_changed()
        self.assertTrue(b._wake.is_set())

    def test_the_device_applies_the_ceiling_of_nothing_as_off_and_the_pause_as_plain(self):
        base = (SRC / "devices" / "base.py").read_text(encoding="utf-8")
        self.assertIn("if self.cap == 0 and state.on:", base)
        self.assertIn("state = state.plain()", base)
        gpu = (SRC / "devices" / "asrock_gpu.py").read_text(encoding="utf-8")
        self.assertIn("if self.cap == 0 and state.on:", gpu)

    def test_the_power_is_asked_only_by_the_one_function_that_touches_windows(self):
        source = (SRC / "battery.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("GetSystemPowerStatus("), 1)
        self.assertEqual(source.count("ctypes.WinDLL("), 1)

    def test_it_polls_every_twelve_seconds(self):
        self.assertEqual(POLL, 12.0)

    def test_the_automatic_layout_marks_include_it(self):
        text = (Path(__file__).parent / "test_automatic_layout.py").read_text(encoding="utf-8")
        self.assertIn('"battery"', text)


if __name__ == "__main__":
    unittest.main()
