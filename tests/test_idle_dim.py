"""Dim when you're idle (idledim.py): after 5, 10, 15 or 30 minutes without a key or mouse move the PC's lights (or all of
them) glide down to a share of their own brightness, and back at the first key or mouse move.
The idle time, the clock, the screen and the call check are stand-ins and the steps are taken by hand (tick), so none of this
depends on the PC it runs on (never the real GetLastInputInfo). Nothing real is touched: a temp settings file, fake lights,
no OpenRGB, Razer, SteelSeries or network."""

import datetime
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import idledim, night
from glowstage.api import Api
from glowstage.config import DEFAULTS, Config
from glowstage.devices.base import Device
from glowstage.effects import MUSIC_EFFECTS
from glowstage.hotkeys import Hotkeys
from glowstage.idledim import HOLD_EVERY, STEP_EVERY, STEPS, IdleDim
from glowstage.manager import DeviceManager
from glowstage.overview import ITEMS, automatic_overview

UI = Path(__file__).parent.parent / "glowstage" / "ui"
SRC = Path(__file__).parent.parent / "glowstage"
MIN = 60.0
BY = "Dim when idle"


class FakeLight(Device):
    def __init__(self, dev_id, group="pc"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True
        self.shown = []

    def show_color(self, rgb, state):
        self.shown.append(state.brightness)

    def power_off(self):
        self.shown.append(0)


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.fan, self.keys, self.lamp = FakeLight("fan"), FakeLight("keys"), FakeLight("lamp", "room")
        for d in (self.fan, self.keys, self.lamp):
            self.m._register(d)
        self.m.update(None, {"on": True, "mode": "color", "color": "#ffffff", "brightness": 100})
        self.m.update(["keys"], {"brightness": 60})
        self.m.update(["lamp"], {"brightness": 80})
        self.t, self.idle_for, self.screen, self.call = 1000.0, 0.0, None, False
        self.d = self.m.idledim = IdleDim(self.m, clock=lambda: self.t, idle=lambda: self.idle_for,
                                          call_check=lambda: self.call, screen=lambda: self.screen)
        self.s = self.config["settings"]
        self.s.update({"idle_dim": 10, "idle_dim_lights": "pc", "idle_dim_level": 20})
        self.settle()

    def tearDown(self):
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def settle(self):
        for w in list(self.m.workers.values()):
            for _ in range(300):
                if not w.busy:
                    break
                threading.Event().wait(0.01)

    def look(self, idle, advance=0.0):
        self.t += advance
        self.idle_for = idle
        self.d.tick()

    def dim(self):
        """Idle for 10 minutes and the glide all the way down."""
        self.look(10 * MIN)
        for _ in range(STEPS):
            self.look(10 * MIN, STEP_EVERY)
        self.settle()

    def caps(self):
        return {d.id: d.cap for d in (self.fan, self.keys, self.lamp)}

    def log(self):
        return [c for c in self.m.change_log() if c.get("by") == BY]


class Dimming(Rig):
    def test_nothing_before_the_time_and_dims_at_the_time(self):
        self.look(10 * MIN - 1)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.look(10 * MIN)
        self.assertTrue(self.d.active)
        self.assertIsNotNone(self.fan.cap)

    def test_a_light_that_glides_by_itself_gets_one_command_at_the_end(self):
        self.fan.fades = True                     # (the fan follows each step; the keyboard here is like a Wi-Fi bulb)
        self.look(10 * MIN)
        self.settle()
        sent = len(self.keys.shown)
        for _ in range(STEPS - 2):
            self.look(10 * MIN, STEP_EVERY)
            self.settle()
        self.assertEqual(len(self.keys.shown), sent)          # (nothing new sent on the way down)
        self.assertEqual(self.fan.cap, 40)
        self.look(10 * MIN, STEP_EVERY)
        self.settle()
        self.assertEqual(self.keys.shown[-1], 12)            # (one command, straight to where the glide ends)

    def test_it_glides_down_in_steps_to_a_share_of_each_lights_own_brightness(self):
        self.fan.fades = self.keys.fades = True   # (lights that take quick updates follow every step)
        steps = []
        self.look(10 * MIN)
        steps.append((self.fan.cap, self.keys.cap))
        for _ in range(STEPS - 1):
            self.look(10 * MIN, STEP_EVERY)
            steps.append((self.fan.cap, self.keys.cap))
        self.assertEqual(steps, [(80, 48), (60, 36), (40, 24), (20, 12)])
        self.look(10 * MIN, STEP_EVERY)           # (the glide is over: nothing more)
        self.assertEqual((self.fan.cap, self.keys.cap), (20, 12))
        self.settle()
        self.assertEqual((self.fan.shown[-1], self.keys.shown[-1]), (20, 12))

    def test_each_level_offered(self):
        for level, want in ((10, 10), (30, 30), (50, 50)):
            with self.subTest(level=level):
                self.s["idle_dim_level"] = level
                self.dim()
                self.assertEqual(self.fan.cap, want)
                self.look(0)
                self.assertIsNone(self.fan.cap)

    def test_the_pc_lights_only_or_all_of_them(self):
        self.dim()
        self.assertIsNone(self.lamp.cap)
        self.look(0)
        self.s["idle_dim_lights"] = "all"
        self.dim()
        self.assertEqual(self.lamp.cap, 16)

    def test_every_time_offered_works_and_off_is_off(self):
        for minutes in (5, 10, 15, 30):
            with self.subTest(minutes=minutes):
                self.look(0)
                self.s["idle_dim"] = minutes
                self.look(minutes * MIN - 1)
                self.assertFalse(self.d.active)
                self.look(minutes * MIN)
                self.assertTrue(self.d.active)
        self.look(0)
        self.s["idle_dim"] = 0
        self.look(99 * MIN)
        self.assertFalse(self.d.active)

    def test_switched_off_while_dimmed_brings_the_lights_back(self):
        self.dim()
        self.s["idle_dim"] = 0
        self.look(10 * MIN, STEP_EVERY)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})

    def test_a_light_that_is_off_or_already_dim_is_left_alone(self):
        self.m.update(["fan"], {"on": False})
        self.m.update(["keys"], {"brightness": 1})
        self.dim()
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})

    def test_the_idle_clock_unknown_does_nothing(self):
        self.d._idle = lambda: None
        self.d.tick()
        self.assertFalse(self.d.active)


class Returning(Rig):
    def test_the_first_key_or_mouse_move_glides_back_to_exactly_what_it_was(self):
        self.dim()
        self.look(0.3)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.assertFalse(self.d.active)
        self.settle()
        self.assertEqual((self.fan.shown[-1], self.keys.shown[-1]), (100, 60))
        self.assertEqual({i: st.brightness for i, st in self.m.states.items()}, {"fan": 100, "keys": 60, "lamp": 80})

    def test_the_lights_come_back_even_at_once_after_the_first_step(self):
        self.look(10 * MIN)
        self.look(1.0, 0.5)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})

    def test_it_dims_again_the_next_time_you_are_idle_but_not_twice_in_one_stretch(self):
        self.dim()
        self.look(0)
        self.look(10 * MIN, 5)
        self.assertTrue(self.d.active)
        self.look(0)
        self.look(5 * MIN)                          # (not long enough)
        self.assertFalse(self.d.active)

    def test_the_watch_is_quick_while_dimmed_and_calm_while_waiting(self):
        self.assertGreaterEqual(idledim.POLL, 5.0)
        self.assertLessEqual(idledim.WATCH, 0.5)


class DoesNotDim(Rig):
    """Each of these keeps a dim from starting, and it starts when it is over and you are still idle."""

    def check(self, hold, release):
        hold()
        self.look(10 * MIN)
        self.assertFalse(self.d.active)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        release()
        self.look(10 * MIN, HOLD_EVERY)
        self.assertTrue(self.d.active)

    def test_a_game_or_video_in_full_screen(self):
        for what in ("game", "video"):
            with self.subTest(what=what):
                self.check(lambda: setattr(self, "screen", what), lambda: setattr(self, "screen", None))
                self.look(0)

    def test_a_call(self):
        self.check(lambda: setattr(self, "call", True), lambda: setattr(self, "call", False))

    def test_the_light_show(self):
        self.m.update(["lamp"], {"mode": "effect", "effect": "music_show"})
        self.s["idle_dim_lights"] = "all"
        self.assertTrue(self.m.show_running())
        self.look(10 * MIN)
        self.assertFalse(self.d.active)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})

    def test_the_timers_and_the_other_things_that_run_by_themselves(self):
        for name in ("focus", "sleep", "wake", "breathe", "countdown", "newyear", "cycle", "wallpaper", "automations"):
            with self.subTest(name=name):
                old = getattr(self.m, name)
                setattr(self.m, name, SimpleNamespace(active=True))
                try:
                    self.look(10 * MIN, HOLD_EVERY)
                    self.assertFalse(self.d.active, name)
                finally:
                    setattr(self.m, name, old)
        self.look(10 * MIN, HOLD_EVERY)
        self.assertTrue(self.d.active)

    def test_the_real_timers_count(self):
        self.m.sleep.until = 5e9                    # (a sleep timer that runs)
        self.look(10 * MIN)
        self.assertFalse(self.d.active)
        self.m.sleep.until = 0.0
        self.m.focus.phase = "work"
        self.look(10 * MIN, HOLD_EVERY)
        self.assertFalse(self.d.active)
        self.m.focus.phase = ""
        self.look(10 * MIN, HOLD_EVERY)
        self.assertTrue(self.d.active)

    def test_while_the_lights_are_off_for_you_or_just_came_back(self):
        self.m.away._off = {}                       # (away.py has the lights off)
        self.look(10 * MIN)
        self.assertFalse(self.d.active)
        self.m.away._off = None
        self.m.away.back_at = __import__("time").monotonic()
        self.look(10 * MIN, HOLD_EVERY)
        self.assertFalse(self.d.active)

    def test_a_light_that_moves_with_the_music_stays_as_it_is(self):
        look = sorted(MUSIC_EFFECTS - {"music_show"})[0]
        self.m.update(["fan"], {"mode": "effect", "effect": look})
        self.m.update(["keys"], {"pulse": 60})
        self.dim()
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.look(0)
        self.m.update(["keys"], {"pulse": 0})
        self.dim()
        self.assertEqual(self.keys.cap, 12)         # (the others dim)

    def test_a_call_that_starts_while_the_lights_are_dimmed_brings_them_back(self):
        self.dim()
        self.call = True
        self.look(10 * MIN, 0.5)                    # (not looked at yet: the registry isn't read twice a second)
        self.assertTrue(self.d.active)
        self.look(10 * MIN, HOLD_EVERY)
        self.assertFalse(self.d.active)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})


class Together(Rig):
    def at_night(self):
        clock = mock.patch.object(night, "time", SimpleNamespace(time=lambda: datetime.datetime(2026, 11, 28, 23, 30).timestamp()))
        clock.start()
        self.addCleanup(clock.stop)

    def test_with_the_night_limit_the_lowest_ceiling_wins_and_a_dim_is_of_what_shows(self):
        self.at_night()
        self.m.night.configure(True, "23:00", "07:00", 30)
        self.assertEqual(self.fan.cap, 30)
        self.dim()
        self.assertEqual(self.fan.cap, 6)           # (20% of the 30% the light shows, not of its own 100)
        self.look(0)
        self.assertEqual(self.fan.cap, 30)          # (back to the night limit, not to nothing)

    def test_the_night_limit_that_starts_or_ends_while_dimmed_keeps_the_dim(self):
        self.dim()
        self.at_night()
        self.m.night.configure(True, "23:00", "07:00", 75)
        self.assertEqual(self.fan.cap, 20)          # (the dim is lower than the night limit)
        self.assertEqual(self.keys.cap, 12)
        self.m.night.configure(False, "23:00", "07:00", 75)
        self.assertEqual(self.fan.cap, 20)
        self.look(0)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})

    def test_a_light_you_leave_alone_is_never_dimmed(self):
        self.m.set_locked("fan", True)
        self.dim()
        self.assertEqual(self.caps(), {"fan": None, "keys": 12, "lamp": None})
        self.settle()
        self.assertEqual(self.fan.shown[-1], 100)

    def test_locking_a_light_while_it_is_dimmed_gives_it_back(self):
        self.dim()
        self.m.set_locked("fan", True)
        self.assertIsNone(self.fan.cap)
        self.settle()
        self.assertEqual(self.fan.shown[-1], 100)
        self.look(10 * MIN, STEP_EVERY)
        self.assertIsNone(self.fan.cap)
        self.assertEqual(self.keys.cap, 12)

    def test_the_lamp_ok_to_wake_holds_is_left_alone(self):
        with mock.patch.object(self.m.oktowake, "held_ids", lambda: {"fan"}):
            self.dim()
            self.assertEqual(self.caps(), {"fan": None, "keys": 12, "lamp": None})

    def test_lights_that_show_something_keep_their_color(self):
        self.m.micmute.painted = "fan"
        self.dim()
        self.assertEqual(self.caps(), {"fan": None, "keys": 12, "lamp": None})
        self.m.micmute.painted = None
        self.look(0)
        for name, light in (("netwatch", "fan"), ("rainwatch", "fan")):
            with self.subTest(name=name):
                getattr(self.m, name).painted = light
                self.dim()
                self.assertIsNone(self.fan.cap)
                getattr(self.m, name).painted = None
                self.look(0)
        self.m.attention._painted = frozenset({"fan"})
        self.dim()
        self.assertIsNone(self.fan.cap)
        self.m.attention._painted = frozenset()
        self.look(0)
        self.m._identifying.add("fan")
        self.dim()
        self.assertIsNone(self.fan.cap)
        self.m._identifying.discard("fan")

    def test_a_light_that_starts_to_show_something_while_dimmed_is_let_go(self):
        self.dim()
        self.assertEqual(self.fan.cap, 20)
        self.m.netwatch.painted = "fan"
        self.look(10 * MIN, 0.5)
        self.assertIsNone(self.fan.cap)
        self.assertEqual(self.keys.cap, 12)
        self.settle()
        self.assertEqual(self.fan.shown[-1], 100)

    def test_the_overlays_light_keeps_its_own_effective_look(self):
        seen = []
        self.m.micmute.effective = lambda i, st: seen.append(i) or st
        self.dim()
        self.assertIn("fan", seen)


class WithAway(Rig):
    def test_dimmed_first_then_the_screen_goes_off(self):
        self.s["away_lights"] = "pc"
        self.dim()
        self.m.away.set("screen off", True)
        self.settle()
        self.assertFalse(self.m.states["fan"].on)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})   # (let go: off from where it was, no flash of full)
        self.assertEqual(self.fan.shown[-1], 0)
        self.m.away.set("screen off", False)            # you're back: input first, then the lights
        self.look(0)
        self.settle()
        self.assertTrue(self.m.states["fan"].on)
        self.assertEqual((self.fan.shown[-1], self.keys.shown[-1]), (100, 60))
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.assertEqual({i: st.brightness for i, st in self.m.states.items()}, {"fan": 100, "keys": 60, "lamp": 80})
        self.assertTrue(all(c["on"] for c in self.config["states"].values()))
        self.assertEqual(self.config["states"]["fan"]["brightness"], 100)

    def test_away_first_then_idle_dims_nothing_while_it_holds_the_lights(self):
        self.s["away_lights"] = "pc"
        self.m.away.set("locked", True)
        self.look(10 * MIN)
        self.assertFalse(self.d.active)
        self.m.away.set("locked", False)
        self.look(10 * MIN)                             # (the lights just came back: still not dimmed)
        self.assertFalse(self.d.active)
        self.settle()
        self.assertEqual((self.fan.shown[-1], self.keys.shown[-1]), (100, 60))
        self.look(0)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})

    def test_dimmed_lights_that_away_leaves_on_stay_dimmed_until_you_are_back(self):
        self.s["away_lights"] = "pc"
        self.s["idle_dim_lights"] = "all"
        self.dim()
        self.m.away.set("locked", True)
        self.look(10 * MIN, 1.0)
        self.assertEqual(self.lamp.cap, 16)             # (the room light is not away's: it stays dim)
        self.assertIsNone(self.fan.cap)
        self.m.away.set("locked", False)
        self.look(0)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.settle()
        self.assertEqual(self.lamp.shown[-1], 80)

    def test_away_with_nothing_chosen_does_not_stop_the_dim(self):
        self.s["away_lights"] = ""
        self.m.away.set("screen off", True)
        self.look(10 * MIN)
        self.assertTrue(self.d.active)


class Closing(Rig):
    def test_closing_gives_the_dimmed_lights_their_own_look_back(self):
        self.dim()
        self.settle()
        seen = {d.id: len(d.shown) for d in (self.fan, self.keys)}
        self.d.stop()
        self.settle()
        self.assertFalse(self.d.active)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.assertGreater(len(self.keys.shown), seen["keys"])      # (sent again at its own brightness)
        self.assertEqual(self.keys.shown[-1], 60)

    def test_closing_while_windows_shuts_down_lights_nothing(self):
        # (the PC's lights were switched off for the shutdown: their looks sent back now would light them again)
        self.dim()
        self.m.lights_off_now(pc=True, room=False)
        self.settle()
        self.assertEqual((self.fan.shown[-1], self.keys.shown[-1]), (0, 0))
        seen = {d.id: len(d.shown) for d in (self.fan, self.keys)}
        self.d.stop()
        self.settle()
        self.assertEqual({d.id: len(d.shown) for d in (self.fan, self.keys)}, seen)
        self.assertFalse(self.d.active)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})


class ChangedMeanwhile(Rig):
    def test_a_change_by_hand_ends_the_dim_for_that_light_and_is_kept(self):
        self.dim()
        self.m.update(["fan"], {"brightness": 70}, by_hand=True)
        self.assertIsNone(self.fan.cap)                 # (at once, before the next look: no moment of the old dim over the new level)
        self.settle()
        self.assertEqual(self.fan.shown[-1], 70)
        self.assertEqual(self.config["states"]["fan"]["brightness"], 70)
        self.assertEqual(self.keys.cap, 12)             # (the others stay dim)
        self.look(10 * MIN, 1.0)
        self.assertIsNone(self.fan.cap)                 # (and is not dimmed again)
        self.assertEqual(self.m.states["fan"].brightness, 70)

    def test_a_preset_or_a_schedule_is_a_change_too(self):
        self.dim()
        self.m.update(None, {"brightness": 50})
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})
        self.settle()
        self.assertEqual(self.fan.shown[-1], 50)
        self.look(10 * MIN, 1.0)
        self.assertFalse(self.d.active)
        self.look(10 * MIN, 99)                         # (still the same idle stretch: not dimmed again)
        self.assertFalse(self.d.active)
        self.look(0)
        self.look(10 * MIN, 5)                          # (the next one is)
        self.assertEqual(self.fan.cap, 40)

    def test_a_light_switched_on_from_the_phone_while_idle_is_not_dimmed_five_seconds_later(self):
        self.m.update(["fan"], {"on": False})
        self.dim()
        self.m.update(["fan"], {"on": True})
        self.look(10 * MIN, 5)
        self.assertIsNone(self.fan.cap)
        self.assertEqual(self.keys.cap, 12)

    def test_switching_a_dimmed_light_off_and_on_gives_it_its_own_brightness(self):
        self.dim()
        self.m.update(["fan"], {"on": False})
        self.m.update(["fan"], {"on": True})
        self.assertIsNone(self.fan.cap)
        self.settle()
        self.assertEqual(self.fan.shown[-1], 100)

    def test_lights_that_come_online_or_go_while_dimmed_do_no_harm(self):
        self.dim()
        self.fan.online = False
        self.look(10 * MIN, 1.0)
        self.keys.online = False
        self.look(10 * MIN, 1.0)
        self.look(0)
        self.assertEqual(self.caps(), {"fan": None, "keys": None, "lamp": None})


class NothingIsSaved(Rig):
    def test_no_state_the_file_or_undo_changes(self):
        states = {i: st.to_dict() for i, st in self.m.states.items()}
        saved = {i: dict(v) for i, v in self.config["states"].items()}
        steps = len(self.m.undo_history().get("steps", [])) if isinstance(self.m.undo_history(), dict) else None
        real = [c for c in self.m.change_log() if not c.get("kind")]
        self.dim()
        self.assertEqual({i: st.to_dict() for i, st in self.m.states.items()}, states)
        self.assertEqual({i: dict(v) for i, v in self.config["states"].items()}, saved)
        self.m.config.save_now()
        self.assertEqual(self.m.config["states"]["fan"]["brightness"], 100)
        self.assertEqual([c for c in self.m.change_log() if not c.get("kind")], real)
        if steps is not None:
            self.assertEqual(len(self.m.undo_history().get("steps", [])), steps)
        self.look(0)
        self.assertEqual({i: st.to_dict() for i, st in self.m.states.items()}, states)

    def test_a_preset_saved_while_dimmed_has_the_real_brightness(self):
        self.dim()
        self.m.save_preset("Mine")
        mine = [p for p in self.config.data["presets"] if p.get("name") == "Mine"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["states"]["fan"]["brightness"], 100)
        self.assertEqual(mine[0]["states"]["keys"]["brightness"], 60)

    def test_the_history_tells_it_as_two_signals(self):
        self.dim()
        self.look(0)
        got = self.log()
        self.assertEqual([c["what"] for c in got], ["Back at their own brightness", "Dimmed: you were away from the keys for 10 minutes"])
        self.assertTrue(all(c["kind"] == "signal" for c in got))
        self.assertEqual(sorted(got[1]["lights"]), ["fan", "keys"])

    def test_a_dim_with_every_light_changed_meanwhile_says_only_the_start(self):
        self.dim()
        self.m.update(None, {"brightness": 40})
        self.look(10 * MIN, 1.0)
        self.assertEqual([c["what"] for c in self.log()], ["Dimmed: you were away from the keys for 10 minutes"])


class Setting(Rig):
    def test_a_fresh_file_has_it_off_and_the_manager_has_it(self):
        self.assertIsInstance(self.m.idledim, IdleDim)
        self.assertIsInstance(DeviceManager(Config(Path(self.tmp.name) / "other.json")).idledim, IdleDim)
        d = DEFAULTS["settings"]
        self.assertEqual((d["idle_dim"], d["idle_dim_lights"], d["idle_dim_level"]), (0, "pc", 20))

    def test_what_is_in_the_file_is_cleaned(self):
        for after, want in ((10, 10), ("15", 15), (7, 0), ("abc", 0), (True, 0), (None, 0), (1e9, 0), (30.0, 30), ([], 0)):
            self.s["idle_dim"] = after
            self.assertEqual(self.d.settings["after"], want, after)
        for lights, want in (("all", "all"), ("pc", "pc"), ("", "pc"), (5, "pc"), ("room", "pc")):
            self.s["idle_dim_lights"] = lights
            self.assertEqual(self.d.settings["lights"], want, lights)
        for level, want in ((10, 10), ("50", 50), (99, 20), (None, 20), (True, 20), ("x", 20)):
            self.s["idle_dim_level"] = level
            self.assertEqual(self.d.settings["level"], want, level)

    def test_a_damaged_file_never_raises_and_dims_nothing(self):
        self.s["idle_dim"] = {"x": 1}
        self.look(99 * MIN)
        self.assertFalse(self.d.active)

    def test_checked_before_saved(self):
        self.assertEqual([idledim.check("idle_dim", v) for v in (0, "0", "", None, False, 5, "30")], [0, 0, 0, 0, 0, 5, 30])
        for bad in (7, "x", -5, 3.5, [5], True, 31):
            with self.assertRaises(ValueError, msg=bad):
                idledim.check("idle_dim", bad)
        for bad in ("", "room", None, 3, "PC"):
            with self.assertRaises(ValueError, msg=bad):
                idledim.check("idle_dim_lights", bad)
        for bad in (0, 15, "x", None, 100, True):
            with self.assertRaises(ValueError, msg=bad):
                idledim.check("idle_dim_level", bad)

    def test_the_window_saves_through_set_setting_and_it_is_used_at_once(self):
        from glowstage.hotkeys import Hotkeys     # (the call wants an app: a stand-in with what it touches)
        api = Api(SimpleNamespace(config=self.config, manager=self.m, hotkeys=Hotkeys(self.m)))
        self.s["idle_dim"] = 0
        for key, value, saved in (("idle_dim", "15", 15), ("idle_dim_lights", "all", "all"), ("idle_dim_level", "30", 30), ("idle_dim", "0", 0)):
            got = api.set_setting(key, value)
            self.assertTrue(got["ok"], got)
            self.assertEqual(self.s[key], saved)
        for key, value in (("idle_dim", "7"), ("idle_dim", "banana"), ("idle_dim_lights", "room"), ("idle_dim_level", 15), ("idle_dim_level", {"a": 1})):
            before = self.s[key]
            got = api.set_setting(key, value)
            self.assertFalse(got["ok"], (key, value))
            self.assertEqual(self.s[key], before)

    def test_the_wake_up_of_the_thread_is_asked_for(self):
        self.d._wake.clear()
        Api(SimpleNamespace(config=self.config, manager=self.m, hotkeys=Hotkeys(self.m))).set_setting("idle_dim", "5")
        self.assertTrue(self.d._wake.is_set())

    def test_the_summary_for_the_report(self):
        self.assertIn("after 10 min", self.d.summary())
        self.s["idle_dim"] = 0
        self.assertEqual(self.d.summary(), "off")


class Overview(Rig):
    def one(self):
        return [i for i in automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12, 0)) if i["id"] == "idle_dim"]

    def test_it_is_in_the_list_with_the_persons_own_values(self):
        got = self.one()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "Dim when you're idle")
        self.assertEqual(got[0]["go"], "idle_dim")
        self.assertIn("After 10 minutes without the keyboard or mouse, the PC's lights dim to 20% of their brightness", got[0]["detail"])
        self.s.update({"idle_dim": 30, "idle_dim_lights": "all", "idle_dim_level": 50})
        self.assertIn("After 30 minutes", self.one()[0]["detail"])
        self.assertIn("all your lights dim to 50%", self.one()[0]["detail"])

    def test_off_or_damaged_is_not_in_the_list(self):
        for off in (0, "x", 7, None, {}):
            self.s["idle_dim"] = off
            self.assertEqual(self.one(), [], off)

    def test_the_item_is_in_the_order_next_to_stepping_away(self):
        names = [f.__name__ for f in ITEMS]
        self.assertEqual(names.index("idle_dim"), names.index("stepping_away") + 1)


class TheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.setup = (UI / "setup.js").read_text(encoding="utf-8")
        cls.commands = (UI / "commands.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.part = cls.setup[cls.setup.index("function idleDimRows"):cls.setup.index("/* \"Pulse when a program wants your attention\"")]

    def test_setup_has_the_line_in_automatic_next_to_stepping_away(self):
        auto = self.setup[self.setup.index("function automaticSection"):self.setup.index("function idleDimRows")]
        self.assertLess(auto.index('choice("away_lights"'), auto.index('["idle_dim", () => idleDimRows()]'))
        self.assertLess(auto.index('["idle_dim", () => idleDimRows()]'), auto.index('["obs", () => obsLooks(pick)]'))
        self.assertIn('autoLine("idle_dim", "You\'re idle"', self.part)
        self.assertIn('"aria-label": "You\'re idle: dim the lights after"', self.part)

    def test_the_times_the_lights_and_the_levels_are_the_ones_offered(self):
        self.assertIn("[5, 10, 15, 30]", self.part)
        self.assertIn("[10, 20, 30, 50]", self.part)
        self.assertEqual(idledim.AFTER, (5, 10, 15, 30))
        self.assertEqual(idledim.LEVELS, (10, 20, 30, 50))
        self.assertIn('["pc", "The PC\'s lights"], ["all", "All lights"]', self.part)
        self.assertIn('["0", "Never"]', self.part)

    def test_the_other_rows_show_only_once_it_is_on_and_they_save_through_set_setting(self):
        self.assertIn("body: after ? [", self.part)
        for key in ("idle_dim_lights", "idle_dim_level"):
            self.assertIn(f'"{key}"', self.part)
        self.assertIn('callRaw("set_setting", key, e.target.value)', self.part)
        self.assertIn("toast((r && r.error)", self.part)

    def test_ctrl_k_finds_it(self):
        self.assertIn('go: "idle_dim"', self.commands)
        self.assertIn("When you're idle: dim the lights", self.commands)
        self.assertIn('where: "Setup · Automatic"', self.commands[self.commands.index('go: "idle_dim"') - 120:self.commands.index('go: "idle_dim"')])

    def test_the_row_has_its_find_mark(self):
        # (pick() puts its key on the row as data-find, and the overview's "go" is that key)
        self.assertIn('"data-find": key', self.setup)
        self.assertIn('"idle_dim"', self.setup)

    def test_the_preview_has_a_flag_and_the_list_item(self):
        self.assertIn("idledim", self.mock)
        self.assertIn("idle_dim: /[?&]idledim\\b/.test(location.search) ? 10 : 0", self.mock)
        self.assertIn('add("idle_dim", "Dim when you\'re idle"', self.mock)
        self.assertIn("Number(v)", self.mock)

    def test_the_words_are_plain_english_without_exclamation_marks(self):
        for text in (self.part, (SRC / "idledim.py").read_text(encoding="utf-8")):
            self.assertNotRegex(text, r"[A-Za-z.]!")
        for word in ("colour", "dimmed down to"):
            self.assertNotIn(word, self.part)


class Wiring(unittest.TestCase):
    def test_the_manager_runs_and_stops_it_and_the_hook_is_in_apply(self):
        manager = (SRC / "manager.py").read_text(encoding="utf-8")
        self.assertIn('"idledim"', manager[manager.index("def start(self)"):manager.index("def _discover_direct")])
        self.assertIn("self.idledim.stop", manager)
        self.assertIn("self.idledim.touched(dev_id)", manager[manager.index("def _apply"):manager.index("# ---- why did my lights change")])
        self.assertIn("self.idledim.cap_for(dev_id)", manager)

    def test_the_night_limit_asks_the_manager_for_the_combined_ceiling(self):
        source = (SRC / "night.py").read_text(encoding="utf-8")
        self.assertIn("self.manager.cap_for(dev.id)", source)
        self.assertIn("m.cap_for(dev.id)", source)

    def test_the_real_idle_clock_is_the_updaters_and_is_not_called_in_tests(self):
        source = (SRC / "idledim.py").read_text(encoding="utf-8")
        self.assertIn("from .updater import idle_seconds", source)

    def test_it_is_only_a_thread_that_looks_every_five_seconds(self):
        self.assertEqual(idledim.POLL, 5.0)


if __name__ == "__main__":
    unittest.main()
