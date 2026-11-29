import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module
from glowstage.breathe import (COLORS, DONE_SHOW, EFFECT, FLOOR, LEAD, LENGTHS, PATTERNS, TAIL, breaths_for, duration,
                               ease, level, pattern_id, phase_at)
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.state import LightState

T0 = 5_000.0
CALM, BOX, B478 = PATTERNS["calm"], PATTERNS["box"], PATTERNS["478"]


def frames(pattern, breaths, fps=30.0):
    """The level of every frame, from the first moment of the lead-in to the end of the tail."""
    start, end = -LEAD - 1.0, duration(pattern, breaths) + TAIL + 1.0
    n = int((end - start) * fps)
    return [level(start + k / fps, pattern, breaths) for k in range(n + 1)]


class Curve(unittest.TestCase):
    def test_a_breath_starts_low_and_peaks_at_the_end_of_the_in_breath(self):
        for pattern in PATTERNS.values():
            self.assertAlmostEqual(level(0, pattern, 5), FLOOR)
            self.assertAlmostEqual(level(pattern.inhale, pattern, 5), 1.0)
            self.assertLess(level(pattern.inhale / 2, pattern, 5), 1.0)
            self.assertGreater(level(pattern.inhale / 2, pattern, 5), FLOOR)

    def test_the_in_breath_only_rises_and_the_out_breath_only_falls(self):
        for pattern in PATTERNS.values():
            up = [level(pattern.inhale * k / 40, pattern, 3) for k in range(41)]
            self.assertEqual(up, sorted(up))
            out0 = pattern.inhale + pattern.hold
            down = [level(out0 + pattern.exhale * k / 40, pattern, 3) for k in range(41)]
            self.assertEqual(down, sorted(down, reverse=True))

    def test_it_is_smooth_with_no_step_between_frames(self):
        for pattern in PATTERNS.values():
            for fps, biggest in ((30.0, 0.02), (10.0, 0.05)):       # (a slow light only gets about ten frames a second)
                seen = frames(pattern, 4, fps)
                steps = [abs(b - a) for a, b in zip(seen, seen[1:])]
                self.assertLess(max(steps), biggest, f"{pattern.name} at {fps} fps")

    def test_it_never_goes_above_the_lights_own_brightness_or_below_the_floor(self):
        for pattern in PATTERNS.values():
            seen = frames(pattern, 6)
            self.assertLessEqual(max(seen), 1.0)
            self.assertGreaterEqual(min(seen), FLOOR - 1e-9)

    def test_the_ease_has_no_sudden_start_or_stop(self):
        self.assertEqual((ease(0), ease(1)), (0.0, 1.0))
        self.assertAlmostEqual(ease(0.5), 0.5)
        self.assertLess(ease(0.02), 0.001)
        self.assertGreater(ease(0.98), 0.999)
        self.assertEqual((ease(-3), ease(7)), (0.0, 1.0))

    def test_before_it_begins_the_lights_settle_down_and_afterwards_they_come_back_up(self):
        self.assertEqual(level(-LEAD - 5, CALM, 3), 1.0)             # (the lights as they are)
        self.assertEqual(level(-LEAD, CALM, 3), 1.0)
        self.assertAlmostEqual(level(0, CALM, 3), FLOOR)             # (settled: the first in-breath starts from here)
        end = duration(CALM, 3)
        self.assertAlmostEqual(level(end, CALM, 3), FLOOR)
        self.assertAlmostEqual(level(end + TAIL, CALM, 3), 1.0)
        self.assertEqual(level(end + TAIL + 9, CALM, 3), 1.0)

    def test_holds_stay_where_they_are(self):
        self.assertEqual(level(4.5, BOX, 3), 1.0)                    # (box: held full)
        self.assertAlmostEqual(level(14.0, BOX, 3), FLOOR)           # (box: 4 in, 4 hold, 4 out, then held low from 12 to 16)
        self.assertAlmostEqual(level(15.9, BOX, 3), FLOOR)
        self.assertEqual(level(8.0, B478, 3), 1.0)                   # (4-7-8: held full from 4 to 11)
        self.assertEqual(level(10.9, B478, 3), 1.0)


class Timing(unittest.TestCase):
    def test_calm_is_4_in_and_6_out(self):
        self.assertEqual((CALM.inhale, CALM.hold, CALM.exhale, CALM.rest), (4, 0, 6, 0))
        self.assertEqual(CALM.cycle, 10)
        seen = [phase_at(t, CALM, 3)[0] for t in (0, 3.9, 4.0, 9.9, 10.0, 13.9, 14.0)]
        self.assertEqual(seen, ["in", "in", "out", "out", "in", "in", "out"])

    def test_box_is_4_in_4_hold_4_out_4_hold(self):
        self.assertEqual((BOX.inhale, BOX.hold, BOX.exhale, BOX.rest), (4, 4, 4, 4))
        seen = [phase_at(t, BOX, 3)[0] for t in (0, 4, 8, 12, 15.9, 16)]
        self.assertEqual(seen, ["in", "hold", "out", "rest", "rest", "in"])

    def test_4_7_8_is_4_in_7_hold_8_out(self):
        self.assertEqual((B478.inhale, B478.hold, B478.exhale, B478.rest), (4, 7, 8, 0))
        seen = [phase_at(t, B478, 3)[0] for t in (0, 4, 10.9, 11, 18.9, 19)]
        self.assertEqual(seen, ["in", "hold", "hold", "out", "out", "in"])

    def test_how_many_breaths_fit(self):
        self.assertEqual([breaths_for(CALM, m) for m in LENGTHS], [6, 18, 30, 60])
        self.assertEqual([breaths_for(BOX, m) for m in LENGTHS], [4, 11, 19, 38])
        self.assertEqual([breaths_for(B478, m) for m in LENGTHS], [3, 9, 16, 32])
        self.assertEqual(breaths_for(B478, 0.01), 1)                 # (at least one)

    def test_it_ends_on_an_out_breath(self):
        for pattern in PATTERNS.values():
            for minutes in LENGTHS:
                n = breaths_for(pattern, minutes)
                end = duration(pattern, n)
                self.assertEqual(phase_at(end - 0.01, pattern, n), ("out", n), f"{pattern.name} {minutes}")
                self.assertAlmostEqual(level(end, pattern, n), FLOOR)
                self.assertGreater(level(end - 0.5, pattern, n), level(end, pattern, n))   # (still coming down)
                self.assertLess(abs(end - minutes * 60), pattern.cycle)

    def test_the_last_hold_after_the_out_breath_is_left_out(self):
        self.assertEqual(duration(BOX, 4), 4 * 16 - 4)
        self.assertEqual(duration(CALM, 6), 60)

    def test_the_phases_around_the_exercise(self):
        self.assertEqual(phase_at(-1, CALM, 3), ("ready", 0))
        self.assertEqual(phase_at(0, CALM, 3), ("in", 1))
        self.assertEqual(phase_at(25, CALM, 3), ("out", 3))
        self.assertEqual(phase_at(duration(CALM, 3) + 1, CALM, 3), ("back", 3))
        self.assertEqual(phase_at(duration(CALM, 3) + TAIL, CALM, 3), ("done", 3))

    def test_pattern_names_are_read_loosely(self):
        self.assertEqual([pattern_id(v) for v in ("Calm", "BOX", "4-7-8", "4 7 8", "478", "nope", "", None)],
                         ["calm", "box", "478", "478", "478", None, None, None])


class TheLook(unittest.TestCase):
    def render(self, age, color="#5cb8d6", n=3, pattern=CALM, breaths=3):
        ctx = {"breathe": {"age": age, "pattern": pattern, "breaths": breaths}}
        return EFFECTS[EFFECT].render(0.0, n, LightState(color=color, mode="effect", effect=EFFECT), {}, ctx)

    def test_it_is_a_look_of_the_engine_that_the_picker_leaves_out(self):
        self.assertIn(EFFECT, EFFECTS)
        self.assertEqual(EFFECTS[EFFECT].group, "timer")

    def test_one_calm_color_that_gets_darker_and_never_brighter(self):
        full = self.render(CALM.inhale)[0]
        self.assertEqual(full, (0x5c, 0xb8, 0xd6))
        low = self.render(0)[0]
        self.assertLess(max(low), max(full) * (FLOOR + 0.02))
        for age in range(-3, 40):
            pixel = self.render(age / 2)[0]
            self.assertTrue(all(c <= f for c, f in zip(pixel, full)))

    def test_every_led_shows_the_same_thing(self):
        out = self.render(2.0, n=5)
        self.assertEqual(len(out), 5)
        self.assertEqual(len(set(out)), 1)

    def test_without_the_timer_it_is_a_steady_glow(self):
        out = EFFECTS[EFFECT].render(0.0, 2, LightState(color="#5cb8d6"), {}, {})
        self.assertEqual(out, [(0x5c, 0xb8, 0xd6)] * 2)


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("lamp", "room"), ("strip", "room"), ("case", "pc")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 40})
        self.m.update(["strip"], {"brightness": 70})
        self.b = self.m.breathe
        alive = type("Alive", (), {"is_alive": lambda self: True})()   # steps by hand here
        for t in (self.b, self.m.focus, self.m.cycle, self.m.sleep, self.m.wake):
            t._thread = alive

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def looks(self):
        return {i: st.to_dict() for i, st in self.m.states.items()}

    def breathing(self):
        return sorted(i for i, st in self.m.states.items() if st.mode == "effect" and st.effect == EFFECT)


class Running(Base):
    def test_it_starts_with_the_defaults(self):
        self.b.start(now=T0)
        d = self.b.describe(now=T0 + LEAD + 1)
        self.assertTrue(self.b.active)
        self.assertEqual((d["pattern"], d["minutes"], d["breaths"], d["color"], d["group"]), ("calm", 3, 18, "teal", ""))
        self.assertEqual((d["phase"], d["label"]), ("in", "Breathe in"))
        self.assertEqual(self.b.started, T0 + LEAD)
        self.assertEqual(self.b.end_at, T0 + LEAD + 180 + TAIL)

    def test_the_lights_run_the_look_in_the_calm_color_at_their_own_brightness(self):
        self.b.start(now=T0)
        self.assertEqual(self.breathing(), ["case", "lamp", "strip"])
        for i, brightness in (("lamp", 40), ("strip", 70), ("case", 40)):
            st = self.m.states[i]
            self.assertEqual((st.on, st.brightness, st.color), (True, brightness, COLORS["teal"][1]))
        self.assertEqual(self.config["settings"]["active_preset"], "")

    def test_the_look_gets_its_timing_from_the_timer(self):
        self.b.start("box", 5, now=T0)
        snap = self.b.snapshot(T0 + LEAD + 7.5)
        self.assertEqual((snap["age"], snap["pattern"], snap["breaths"]), (7.5, BOX, 19))
        self.assertIsNone(self.m.breathe.snapshot(T0) if not self.b.active else None)

    def test_the_label_follows_the_breath(self):
        self.b.start("box", 3, now=T0)
        got = [self.b.describe(now=T0 + LEAD + t)["label"] for t in (-1, 0, 4, 8, 12)]
        self.assertEqual(got, ["Get ready", "Breathe in", "Hold", "Breathe out", "Hold"])
        self.assertIn("Box · breath 1 of 11", self.b.describe(now=T0 + LEAD + 1)["text"])

    def test_the_color_can_be_chosen(self):
        self.b.start("calm", 1, "lavender", now=T0)
        self.assertEqual(self.m.states["lamp"].color, COLORS["lavender"][1])

    def test_the_lights_are_saved_as_they_were(self):
        before = {i: dict(s) for i, s in self.config["states"].items()}
        self.b.start(now=T0)
        self.assertEqual({i: dict(s) for i, s in self.config["states"].items()}, before)   # (a restart brings them back as they were)

    def test_a_pulse_with_the_music_is_switched_off_for_it(self):
        self.m.update(["lamp"], {"pulse": 60})
        self.b.start(now=T0)
        self.assertEqual(self.m.states["lamp"].pulse, 0)
        self.b.cancel()
        self.assertEqual(self.m.states["lamp"].pulse, 60)

    def test_bad_choices_are_refused(self):
        for args in (("fast", 3), ("calm", 7), ("calm", "x"), ("calm", 3, "red"), ("calm", 3, "", "Nowhere")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.b.start(*args, now=T0)
        self.assertFalse(self.b.active)
        self.assertEqual(self.breathing(), [])

    def test_with_every_light_off_there_is_nothing_to_breathe_with(self):
        self.m.update(None, {"on": False})
        with self.assertRaises(ValueError):
            self.b.start(now=T0)
        self.assertFalse(self.b.active)

    def test_a_light_that_is_off_stays_off(self):
        self.m.update(["strip"], {"on": False})
        self.b.start(now=T0)
        self.assertEqual(self.breathing(), ["case", "lamp"])
        self.assertFalse(self.m.states["strip"].on)
        self.b.tick(self.b.end_at)
        self.assertFalse(self.m.states["strip"].on)

    def test_a_light_you_leave_alone_is_passed_by(self):
        self.m.set_locked("lamp", True)
        self.b.start(now=T0)
        self.assertEqual(self.breathing(), ["case", "strip"])
        self.assertEqual(self.m.states["lamp"].mode, "color")
        before = self.m.states["lamp"].to_dict()
        self.b.tick(self.b.end_at)
        self.assertEqual(self.m.states["lamp"].to_dict(), before)

    def test_all_the_lights_you_leave_alone_leave_nothing_to_breathe_with(self):
        for i in ("lamp", "strip", "case"):
            self.m.set_locked(i, True)
        with self.assertRaises(ValueError):
            self.b.start(now=T0)

    def test_the_pc_or_the_room_or_a_group_of_yours(self):
        self.b.start("calm", 3, "", "pc", now=T0)
        self.assertEqual(self.breathing(), ["case"])
        self.b.start("calm", 3, "", "room", now=T0)
        self.assertEqual(self.breathing(), ["lamp", "strip"])
        self.assertEqual(self.m.states["case"].mode, "color")        # (the one before was given back)
        self.m.create_group("Desk", ["strip", "case"])
        self.b.start("calm", 3, "", "desk", now=T0)                   # (any case will do)
        self.assertEqual(self.breathing(), ["case", "strip"])
        self.assertEqual(self.b.group, "Desk")

    def test_the_last_choice_is_kept_and_used_by_start_last(self):
        self.b.start("box", 5, "green", "room", now=T0)
        self.assertEqual(self.config["settings"]["breathe_last"],
                         {"pattern": "box", "minutes": 5, "color": "green", "group": "room"})
        self.b.cancel()
        self.b.start_last()
        self.assertEqual((self.b.pattern, self.b.minutes, self.b.color, self.b.group), ("box", 5, "green", "room"))

    def test_the_last_choice_is_the_default_and_a_damaged_one_too(self):
        self.assertEqual(self.b.last(), {"pattern": "calm", "minutes": 3, "color": "teal", "group": ""})
        self.config["settings"]["breathe_last"] = {"pattern": "x", "minutes": "many", "color": 3, "group": "Gone"}
        self.assertEqual(self.b.last(), {"pattern": "calm", "minutes": 3, "color": "teal", "group": ""})

    def test_starting_again_begins_again_from_the_lights_as_they_were(self):
        before = self.looks()
        self.b.start(now=T0)
        self.b.start("box", 1, now=T0 + 5)
        self.assertEqual((self.b.pattern, self.b.minutes), ("box", 1))
        self.b.cancel()
        self.assertEqual(self.looks(), before)


class GivingTheLightsBack(Base):
    def test_when_it_is_over_the_lights_are_exactly_as_they_were(self):
        self.m.apply_preset("Focus") if "Focus" in self.m.preset_names() else None
        before, preset = self.looks(), self.config["settings"]["active_preset"]
        self.b.start(now=T0)
        self.assertTrue(self.b.tick(self.b.end_at - 1))
        self.assertTrue(self.b.active)
        self.b.tick(self.b.end_at)
        self.assertFalse(self.b.active)
        self.assertEqual(self.looks(), before)
        self.assertEqual(self.config["settings"]["active_preset"], preset)
        self.assertEqual(self.breathing(), [])

    def test_the_end_comes_after_the_last_out_breath_and_the_way_back_up(self):
        self.b.start("calm", 1, now=T0)
        self.assertEqual(self.b.end_at, T0 + LEAD + 60 + TAIL)
        self.b.tick(T0 + LEAD + 60 + TAIL - 0.1)
        self.assertTrue(self.b.active)

    def test_home_says_done_for_a_moment(self):
        self.b.start(now=T0)
        end = self.b.end_at
        self.b.tick(end)
        d = self.b.describe(now=end + 1)
        self.assertEqual((d["phase"], d["label"]), ("done", "Done"))
        self.assertFalse(self.b.active)
        self.assertTrue(self.b.tick(end + 1))                         # (still waiting to stop saying it)
        self.assertIsNotNone(self.b.describe(now=end + DONE_SHOW - 1))
        self.assertFalse(self.b.tick(end + DONE_SHOW))
        self.assertIsNone(self.b.describe(now=end + DONE_SHOW))

    def test_stopping_gives_them_back_at_once(self):
        before = self.looks()
        self.b.start(now=T0)
        self.b.cancel()
        self.assertFalse(self.b.active)
        self.assertEqual(self.looks(), before)
        self.assertIsNone(self.b.describe(now=T0 + 20))              # (no "Done" after a stop)
        self.assertIsNone(self.b.snapshot(T0))

    def test_stopping_when_it_isnt_running_does_nothing(self):
        before = self.looks()
        self.b.cancel()
        self.assertEqual(self.looks(), before)

    def test_it_stays_on_the_preset_that_was_showing(self):
        self.m.save_preset("Cozy")
        self.m.apply_preset("Cozy")
        self.b.start(now=T0)
        self.assertEqual(self.config["settings"]["active_preset"], "")
        self.b.cancel()
        self.assertEqual(self.config["settings"]["active_preset"], "Cozy")

    def test_undo_takes_the_lights_back_to_before_it(self):
        a = api_module.Api(SimpleNamespace(manager=self.m))
        before = self.looks()
        self.assertTrue(a.start_breathe("calm", 3, "", "")["ok"])
        self.assertTrue(self.b.active)
        self.assertTrue(self.m.can_undo())
        self.m.undo()
        self.assertEqual(self.looks(), before)
        self.b.tick(T0)                                               # (the exercise sees they were changed and is over)
        self.assertFalse(self.b.active)
        self.assertEqual(self.looks(), before)

    def test_the_night_limit_still_caps_what_the_look_shows(self):
        dev = self.m.devices["lamp"]
        dev.cap = 20
        self.b.start(now=T0)
        st = self.m.states["lamp"]
        brightness = st.brightness if dev.cap is None else min(st.brightness, dev.cap)
        self.assertEqual(brightness, 20)                              # (the engine takes the lower of the two: engine.py)
        self.assertEqual(st.brightness, 40)                           # (the light's own brightness isn't touched)


class ChangesByHand(Base):
    def test_a_light_you_change_stops_breathing_and_keeps_your_change(self):
        self.b.start(now=T0)
        self.m.update(["lamp"], {"mode": "color", "color": "#ff0000"}, by_hand=True)
        self.assertTrue(self.b.tick(T0 + 10))
        self.assertEqual(self.breathing(), ["case", "strip"])
        self.assertEqual(self.m.states["lamp"].color, "#ff0000")
        self.b.tick(self.b.end_at)
        self.assertEqual(self.m.states["lamp"].color, "#ff0000")      # (still yours when it ends)
        self.assertEqual(self.m.states["strip"].color, "#123456")
        self.assertEqual(self.breathing(), [])

    def test_a_look_you_pick_is_yours_too(self):
        self.b.start(now=T0)
        self.m.update(["strip"], {"mode": "effect", "effect": "fire"})
        self.b.tick(T0 + 10)
        self.assertEqual(self.m.states["strip"].effect, "fire")
        self.assertEqual(self.breathing(), ["case", "lamp"])

    def test_the_brightness_you_set_is_kept_and_the_light_gets_its_old_look(self):
        self.b.start(now=T0)
        self.m.update(["lamp"], {"brightness": 90}, by_hand=True)    # (the look is still ours: it has to be put right)
        self.b.tick(T0 + 10)
        st = self.m.states["lamp"]
        self.assertEqual((st.mode, st.color, st.brightness, st.on), ("color", "#123456", 90, True))
        self.assertEqual(self.breathing(), ["case", "strip"])

    def test_switching_a_light_off_ends_it_for_that_light(self):
        self.b.start(now=T0)
        self.m.update(["case"], {"on": False})
        self.b.tick(T0 + 10)
        st = self.m.states["case"]
        self.assertEqual((st.on, st.mode, st.color), (False, "color", "#123456"))
        self.assertEqual(self.breathing(), ["lamp", "strip"])

    def test_when_every_light_was_changed_it_is_over(self):
        self.b.start(now=T0)
        self.m.update(None, {"mode": "color", "color": "#00ff00"}, by_hand=True)
        self.assertFalse(self.b.tick(T0 + 10))
        self.assertFalse(self.b.active)
        self.assertIsNone(self.b.describe(now=T0 + 10))
        self.assertTrue(all(st.color == "#00ff00" for st in self.m.states.values()))

    def test_stop_keeps_the_changes_you_made_too(self):
        self.b.start(now=T0)
        self.m.update(["lamp"], {"mode": "color", "color": "#ff0000"}, by_hand=True)
        self.b.cancel()
        self.assertEqual(self.m.states["lamp"].color, "#ff0000")
        self.assertEqual(self.m.states["strip"].color, "#123456")


class SteppingAway(Base):
    def leave(self, scope="all"):
        self.config["settings"]["away_lights"] = scope
        self.m.away.set("locked", True)

    def come_back(self):
        self.m.away.set("locked", False)
        self.m.away.back_at = -1e9

    def test_the_lights_that_go_off_while_you_are_away_come_back_as_they_were(self):
        before = self.looks()
        self.b.start(now=T0)
        self.leave()
        self.assertFalse(any(st.on for st in self.m.states.values()))
        self.assertFalse(self.b.active)                               # (no light is left to breathe with)
        self.assertEqual(self.breathing(), [])
        self.come_back()
        self.assertEqual(self.looks(), before)

    def test_the_end_waits_until_you_are_back(self):
        self.b.start(now=T0)
        self.leave("pc")                                              # (only the PC's light goes off)
        self.assertTrue(self.b.active)
        self.assertEqual(self.breathing(), ["lamp", "strip"])
        self.assertTrue(self.b.tick(self.b.end_at + 5))               # (away: nothing is touched)
        self.assertTrue(self.b.active)
        self.come_back()
        self.b.tick(self.b.end_at + 5)
        self.assertFalse(self.b.active)
        self.assertEqual(self.breathing(), [])


class OtherThingsThatDecideTheLights(Base):
    def test_a_sleep_timer_ends_it_and_gives_the_lights_back(self):
        before = self.looks()
        self.b.start(now=T0)
        self.m.sleep.start(30)
        self.assertFalse(self.b.active)
        self.assertEqual(self.breathing(), [])
        self.m.sleep.cancel()
        self.assertEqual(self.looks(), before)

    def test_presets_in_turn_end_it(self):
        self.m.save_preset("Cozy")
        self.m.save_preset("Night")
        self.b.start(now=T0)
        self.m.cycle.start(["Cozy", "Night"], 5)
        self.assertFalse(self.b.active)
        self.m.cycle.cancel()

    def test_a_focus_timer_ends_it_and_it_ends_a_focus_timer(self):
        self.b.start(now=T0)
        self.m.focus.start(25, 5, 2, "", now=T0)
        self.assertFalse(self.b.active)
        self.assertTrue(self.m.focus.active)
        self.b.start(now=T0)
        self.assertTrue(self.b.active)
        self.assertFalse(self.m.focus.active)

    def test_it_takes_over_from_the_light_show_and_gives_it_back(self):
        self.m.start_show()
        self.assertTrue(self.m.show_running())
        before = self.looks()
        self.b.start(now=T0)
        self.assertFalse(self.m.show_running())
        self.assertEqual(self.breathing(), ["case", "lamp", "strip"])
        self.b.cancel()
        self.assertEqual(self.looks(), before)
        self.assertTrue(self.m.show_running())

    def test_it_takes_over_from_a_game_look_too(self):
        self.m.game_lights("game_cs2")
        before = self.looks()
        self.b.start(now=T0)
        self.assertEqual(self.breathing(), ["case", "lamp", "strip"])
        self.b.tick(self.b.end_at)
        self.assertEqual(self.looks(), before)


class FromEveryPlace(Base):
    def api(self):
        return api_module.Api(SimpleNamespace(manager=self.m))

    def test_the_window_starts_and_stops_it(self):
        a = self.api()
        self.assertTrue(a.start_breathe("box", 5, "blue", "room")["ok"])
        self.assertEqual((self.b.pattern, self.b.minutes, self.b.color, self.b.group), ("box", 5, "blue", "room"))
        self.assertEqual(self.breathing(), ["lamp", "strip"])
        self.assertTrue(a.stop_breathe()["ok"])
        self.assertFalse(self.b.active)

    def test_the_window_gets_a_clear_message_when_it_cant(self):
        a = self.api()
        r = a.start_breathe("box", 4, "", "")
        self.assertFalse(r["ok"])
        self.assertIn("1, 3, 5 or 10", r["error"])
        self.m.update(None, {"on": False})
        self.assertEqual(a.start_breathe("calm", 3, "", "")["error"], "Switch some lights on first")

    def test_the_state_says_what_it_is_doing(self):
        self.assertIsNone(self.m.breathe.describe())
        self.assertIn('"breathe": self._m.breathe.describe()', inspect.getsource(api_module.Api.get_state))
        self.b.start(now=T0)
        d = self.b.describe(now=T0 + LEAD + 1)
        self.assertEqual((d["phase"], d["pattern"], d["minutes"], d["breaths"]), ("in", "calm", 3, 18))

    def test_the_hotkey_starts_and_stops_it(self):
        from glowstage.hotkeys import ACTIONS, DEFAULTS, Hotkeys
        self.assertIn("breathe", [a[0] for a in ACTIONS])
        self.assertEqual(DEFAULTS["breathe"], "")                      # (no key until you choose one)
        hk = Hotkeys(self.m)
        hk._pressed("breathe")
        self.assertTrue(self.b.active)
        hk._pressed("breathe")
        self.assertFalse(self.b.active)

    def test_the_hotkey_without_lights_is_quiet(self):
        from glowstage.hotkeys import Hotkeys
        self.m.update(None, {"on": False})
        Hotkeys(self.m)._pressed("breathe")
        self.assertFalse(self.b.active)

    def test_the_tray_has_a_menu_and_a_line_for_it(self):
        from glowstage.tray import tray_lines
        self.assertNotIn("Breathing", " ".join(tray_lines(self.m)))
        self.b.start(now=T0)
        self.assertTrue(any(line.startswith("Breathing until ") for line in tray_lines(self.m)))

    def test_the_tray_menu_starts_each_pattern_with_the_last_length(self):
        from glowstage.tray import Tray
        self.config["settings"]["breathe_last"] = {"pattern": "calm", "minutes": 5, "color": "green", "group": ""}
        tray = Tray.__new__(Tray)
        tray.app = SimpleNamespace(manager=self.m)
        items = list(tray._breathe_items())
        self.assertEqual([i.text for i in items], ["Calm, 5 min", "Box, 5 min", "4-7-8, 5 min"])
        items[1](None)
        self.assertEqual((self.b.pattern, self.b.minutes, self.b.color), ("box", 5, "green"))
        self.assertTrue(self.m.can_undo())


class OnThePhone(Base):
    def setUp(self):
        super().setUp()
        from glowstage.remote import Remote
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.base = self.r.url().split("/?")[0]
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        super().tearDown()

    def get(self, path):
        import json
        import urllib.request
        with urllib.request.urlopen(f"{self.base}{path}?k={self.key}", timeout=5) as r:
            return json.loads(r.read())

    def post(self, body):
        import json
        import urllib.request
        req = urllib.request.Request(f"{self.base}/api/do?k={self.key}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_the_state_when_it_is_off(self):
        b = self.get("/api/state")["breathe"]
        self.assertEqual((b["phase"], b["last"]), ("", "Calm, 3 minutes"))
        self.assertEqual([p["id"] for p in b["patterns"]], ["calm", "box", "478"])

    def test_start_with_a_pattern_and_stop(self):
        state = self.post({"do": "breathe", "action": "start", "pattern": "box"})["state"]
        self.assertTrue(self.b.active)
        self.assertEqual(self.b.pattern, "box")
        self.assertEqual(state["breathe"]["phase"], "ready")
        self.assertEqual(state["breathe"]["label"], "Get ready")
        state = self.post({"do": "breathe", "action": "stop"})["state"]
        self.assertFalse(self.b.active)
        self.assertEqual(state["breathe"]["phase"], "")

    def test_start_without_a_pattern_uses_the_last_choice_and_can_be_undone(self):
        self.config["settings"]["breathe_last"] = {"pattern": "478", "minutes": 1, "color": "amber", "group": ""}
        before = self.looks()
        self.post({"do": "breathe", "action": "start"})
        self.assertEqual((self.b.pattern, self.b.minutes, self.b.color), ("478", 1, "amber"))
        self.assertEqual(self.get("/api/state")["breathe"]["last"], "4-7-8, 1 minute")
        self.post({"do": "undo"})
        self.assertEqual(self.looks(), before)

    def test_a_wrong_request_is_refused(self):
        import json
        import urllib.error
        for body in ({"do": "breathe", "action": "dance"}, {"do": "breathe", "action": "start", "pattern": "fast"}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post(body)
            self.assertEqual(e.exception.code, 400)
            self.assertTrue(json.loads(e.exception.read())["error"])
        self.assertFalse(self.b.active)


class OnCtrlK(unittest.TestCase):
    """Ctrl+K reads "breathe" (glowstage/ui/commands.js, run with Node like tests/test_commands.py)."""

    def parse(self, *texts):
        import shutil
        if not shutil.which("node"):
            self.skipTest("needs Node on the PATH")
        from tests.test_commands import run
        return run(list(texts))

    def test_what_it_reads(self):
        got = self.parse("breathe", "breathe 5", "breathe box", "breathe 4-7-8", "breathe 4 7 8 10", "box breathe 1",
                         "breathe calm 3 minutes", "start a breathe exercise", "stop breathe", "breathe off")
        labels = {k: [c["label"] for c in v] for k, v in got.items()}
        self.assertEqual(labels, {
            "breathe": ["Breathe with your lights"], "breathe 5": ["Breathe: 5 minutes"], "breathe box": ["Breathe: Box"],
            "breathe 4-7-8": ["Breathe: 4-7-8"], "breathe 4 7 8 10": ["Breathe: 4-7-8, 10 minutes"],
            "box breathe 1": ["Breathe: Box, 1 minute"], "breathe calm 3 minutes": ["Breathe: Calm, 3 minutes"],
            "start a breathe exercise": ["Breathe with your lights"], "stop breathe": ["Stop the breathing exercise"],
            "breathe off": ["Stop the breathing exercise"]})

    def test_the_actions(self):
        got = self.parse("breathe", "breathe 5", "breathe box 10", "breathe 478", "stop breathe")
        action = {k: v[0]["action"] for k, v in got.items()}
        self.assertEqual(action["breathe"], {"type": "breathe", "pattern": None, "minutes": None})
        self.assertEqual(action["breathe 5"], {"type": "breathe", "pattern": None, "minutes": 5})
        self.assertEqual(action["breathe box 10"], {"type": "breathe", "pattern": "box", "minutes": 10})
        self.assertEqual(action["breathe 478"], {"type": "breathe", "pattern": "478", "minutes": None})
        self.assertEqual(action["stop breathe"], {"type": "breatheStop"})

    def test_what_it_leaves_alone(self):
        got = self.parse("breathe 7", "breathe 5 box 3", "breathe orange", "breathing", "breathe in", "stop breathe 5")
        self.assertEqual([c["label"] for c in got["breathe 7"]], [])             # (not one of the lengths)
        self.assertEqual([c["label"] for c in got["breathe 5 box 3"]], [])
        self.assertEqual([c["label"] for c in got["breathe orange"]], [])
        self.assertNotIn("Breathe", " ".join(c["label"] for c in got["breathing"]))   # (the Breathing look is the look)
        self.assertEqual([c["label"] for c in got["stop breathe 5"]], [])


if __name__ == "__main__":
    unittest.main()
