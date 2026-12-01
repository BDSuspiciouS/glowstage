"""The soft pulse when a program flashes its taskbar button (attention.py). Nothing here touches
Windows: the shell hook is a stand-in, the program of a window is a dict, the lights are fakes with
recording workers, and the clock is a number we pass in."""

import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

from glowstage import attention
from glowstage.api import Api
from glowstage.attention import (Attention, Gate, HSHELL_FLASH, HSHELL_RUDEAPPACTIVATED, HSHELL_WINDOWACTIVATED,
                                 color_for, decode, duration, glow_level, intensity, level)
from glowstage.colors import hex_to_rgb
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk


class PureParts(unittest.TestCase):
    def test_the_colors_of_the_programs(self):
        expected = {"discord.exe": "#5865f2", "ms-teams.exe": "#6264a7", "teams.exe": "#6264a7",
                    "whatsapp.exe": "#25d366", "slack.exe": "#e01e5a", "telegram.exe": "#2aabee",
                    "signal.exe": "#3a76f0", "olk.exe": "#0078d4", "outlook.exe": "#0078d4",
                    "thunderbird.exe": "#0a84ff", "steam.exe": "#66c0f4", "zoom.exe": "#2d8cff"}
        for exe, color in expected.items():
            self.assertEqual(color_for(exe), color, exe)
        self.assertEqual(color_for("Discord.EXE"), "#5865f2")
        self.assertEqual(color_for("discordcanary.exe"), "#5865f2")

    def test_other_programs_get_your_color_or_amber(self):
        self.assertEqual(color_for("notepad.exe"), "#ffb000")
        self.assertEqual(color_for("notepad.exe", "#00ff64"), "#00ff64")
        self.assertEqual(color_for("notepad.exe", "green"), "#ffb000")      # (a damaged setting is amber)
        self.assertEqual(color_for("", ""), "#ffb000")

    def test_the_shell_messages(self):
        self.assertEqual(decode(HSHELL_FLASH, 77), ("flash", 77))
        self.assertEqual(decode(HSHELL_WINDOWACTIVATED, 5), ("front", 5))
        self.assertEqual(decode(HSHELL_RUDEAPPACTIVATED, 6), ("front", 6))
        self.assertIsNone(decode(1, 5))            # HSHELL_WINDOWCREATED
        self.assertIsNone(decode(0x8002, 5))

    def test_the_curve_is_two_swells_that_start_and_end_dark(self):
        for soft in (False, True):
            d = duration(soft)
            self.assertEqual(intensity(0, soft), 0.0)
            self.assertEqual(intensity(d, soft), 0.0)
            self.assertAlmostEqual(intensity(d / 2, soft), 0.0, places=6)           # (between the two)
            self.assertAlmostEqual(intensity(d / 4, soft), 1.0, places=6)
            self.assertAlmostEqual(intensity(3 * d / 4, soft), 1.0, places=6)
            samples = [intensity(i * d / 400, soft) for i in range(400)]
            peaks = sum(1 for a, b, c in zip(samples, samples[1:], samples[2:]) if b > a and b >= c and b > 0.5)
            self.assertEqual(peaks, 2)

    def test_never_more_than_three_flashes_a_second(self):
        for soft in (False, True):
            self.assertLessEqual(2 / duration(soft), 3)
        self.assertEqual(duration(False), 1.5)
        self.assertGreater(duration(True), duration(False))

    def test_it_goes_no_faster_than_a_soft_swell(self):
        # the biggest jump between two colors sent one step apart stays small
        for soft in (False, True):
            top = max(abs(level(i * 0.07, 100, soft) - level((i + 1) * 0.07, 100, soft)) for i in range(40))
            self.assertLess(top, 40)

    def test_brightness_is_kept_in_bounds(self):
        for own in (1, 10, 50, 100):
            for i in range(0, 200):
                v = level(i * 0.0075, own, False)
                self.assertTrue(1 <= v <= 70)
        self.assertEqual(max(level(i * 0.0075, 100, True) for i in range(300)), 45)       # (softer)
        self.assertEqual(max(level(i * 0.0075, 100, False) for i in range(200)), 70)
        self.assertEqual(max(level(i * 0.0075, 10, False) for i in range(200)), 25)       # (a dim light still shows it)
        self.assertEqual(max(level(i * 0.0075, 40, False) for i in range(200)), 40)       # (never above its own setting)
        self.assertGreaterEqual(min(level(i * 0.0075, 100, False) for i in range(200)), 1)

    def test_the_glow_is_dim_and_never_above_the_lights_own(self):
        self.assertEqual(glow_level(100), 20)
        self.assertEqual(glow_level(8), 8)
        self.assertEqual(glow_level(0), 1)

    def test_once_per_program_every_twenty_seconds(self):
        gate = Gate()
        self.assertTrue(gate.allow("discord.exe", 100))
        self.assertFalse(gate.allow("discord.exe", 100.5))
        self.assertFalse(gate.allow("discord.exe", 119.9))
        self.assertTrue(gate.allow("slack.exe", 101))            # (another program has its own count)
        self.assertTrue(gate.allow("discord.exe", 120))
        self.assertFalse(gate.allow("discord.exe", 125))

    def test_which_lights_the_setting_means(self):
        ids = {"a": 1, "b": 2}
        self.assertEqual(attention.clean_lights("", ["Desk"], ids), "")
        self.assertEqual(attention.clean_lights(None, ["Desk"], ids), "")
        self.assertEqual(attention.clean_lights("all", ["Desk"], ids), "")
        self.assertEqual(attention.clean_lights("group:desk", ["Desk"], ids), "group:Desk")
        self.assertEqual(attention.clean_lights("light:b", ["Desk"], ids), "light:b")
        for bad in ("group:Bed", "light:z", "everything", "light:"):
            with self.assertRaises(ValueError):
                attention.clean_lights(bad, ["Desk"], ids)
        self.assertEqual(attention.clean_light("", ids), "")
        with self.assertRaises(ValueError):
            attention.clean_light("z", ids)
        self.assertEqual(attention.clean_color_setting(""), "#ffb000")
        self.assertEqual(attention.clean_color_setting(" #00FF64 "), "#00ff64")
        with self.assertRaises(ValueError):
            attention.clean_color_setting("green")


class Recorder:
    """Stands in for a light's worker: records every state it is handed."""

    def __init__(self):
        self.sent = []

    def submit(self, state, instant=False):
        self.sent.append((state, instant))


class FakeHook:
    def __init__(self, ok=True):
        self.ok, self.callback, self.starts, self.stops, self._running = ok, None, 0, 0, False

    def start(self):
        self.starts += 1
        self._running = self.ok
        return self.ok

    def stop(self):
        self.stops += 1
        self._running = False

    def running(self):
        return self._running


class Setup(unittest.TestCase):
    OWN_PID = 4242

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.devs, self.rec = {}, {}
        for name in ("a", "b", "c"):
            dev = lk.Keyboard(name, "wled", 10)
            dev.fades = True                  # (a quick local light: it gets a color every step)
            self.m._register(dev)
            self.m.states[name] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
            self.m.workers[name] = self.rec[name] = Recorder()
            self.devs[name] = dev
        self.windows = {101: ("discord.exe", 900), 102: ("notepad.exe", 901), 103: ("glowstage.exe", self.OWN_PID),
                        104: ("pythonw.exe", self.OWN_PID), 105: ("slack.exe", 902)}
        self.hook = FakeHook()
        self.kind = None                      # what holds the screen: None, "game" or "video"
        self.att = Attention(self.m, hook=self.hook, full_screen=lambda: self.kind,
                             programs=lambda hwnd: self.windows.get(hwnd, ("", 0)), own_pid=self.OWN_PID)
        self.m.attention = self.att
        self.settings(attention=True)

    def tearDown(self):
        self.att.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def flash(self, hwnd, now):
        exe, pid = self.windows[hwnd]
        return self.att.flashed(exe, pid, hwnd, now)

    def run_pulse(self, start=100.0, soft=False, step=0.05):
        """Tick through the whole pulse; returns the last time."""
        t = start
        while t <= start + duration(soft) + 0.2:
            self.att.tick(t)
            t += step
        return t

    def colors(self, name):
        return [hex_to_rgb(st.color) for st, _ in self.rec[name].sent if st.mode == "color"]


class Pulsing(Setup):
    def test_a_flash_pulses_in_the_programs_color_and_hands_the_lights_back(self):
        self.assertTrue(self.flash(101, 100.0))
        self.assertEqual(self.att.painted, {"a", "b", "c"})
        self.run_pulse()
        for name in "abc":
            sent = self.rec[name].sent
            self.assertGreater(len(sent), 10)
            self.assertTrue(all(instant for _, instant in sent))
            self.assertEqual({st.color for st, _ in sent[:-1]}, {"#5865f2"})
            self.assertTrue(all(st.on and st.mode == "color" for st, _ in sent[:-1]))
            self.assertIs(sent[-1][0], self.m.states[name])                  # (its own state again)
            self.assertEqual(self.m.config["states"].get(name), None)       # (nothing saved)
        self.assertEqual(self.att.painted, frozenset())
        self.assertFalse(self.att.active())

    def test_the_brightness_swells_twice_and_never_above_the_peak(self):
        self.flash(101, 100.0)
        self.run_pulse()
        levels = [st.brightness for st, _ in self.rec["a"].sent[:-1]]
        self.assertGreaterEqual(max(levels), 60)
        self.assertLessEqual(max(levels), 70)
        self.assertGreaterEqual(min(levels), 1)
        ups = sum(1 for a, b, c in zip(levels, levels[1:], levels[2:]) if b > a and b >= c and b > 50)
        self.assertEqual(ups, 2)

    def test_it_never_sends_more_often_than_every_step(self):
        self.flash(101, 100.0)
        self.att.tick(100.0)
        self.att.tick(100.01)
        self.att.tick(100.02)
        self.assertEqual(len(self.rec["a"].sent), 1)
        self.att.tick(100.08)
        self.assertEqual(len(self.rec["a"].sent), 2)

    def test_lights_on_the_network_get_fewer_colors(self):
        self.devs["b"].fades = False
        self.flash(101, 100.0)
        self.run_pulse()
        self.assertLess(len(self.rec["b"].sent), len(self.rec["a"].sent) / 2)

    def test_the_stream_leaves_the_lights_alone_while_they_pulse(self):
        for name in "abc":
            self.devs[name].streaming = True
            self.m.states[name] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.flash(101, 100.0)
        self.assertEqual(self.m.stream_targets(), [])
        self.run_pulse()
        self.assertEqual({d.id for d, _ in self.m.stream_targets()}, {"a", "b", "c"})

    def test_an_effect_look_continues_afterwards(self):
        st = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.m.states["a"] = st
        self.flash(101, 100.0)
        self.run_pulse()
        self.assertIs(self.rec["a"].sent[-1][0], st)
        self.assertEqual(self.rec["a"].sent[-1][0].mode, "effect")

    def test_a_music_pulse_look_pulses_in_the_color_without_its_own_pulse(self):
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000", "pulse": 60})
        self.flash(101, 100.0)
        self.att.tick(100.0)
        self.assertEqual(self.rec["a"].sent[0][0].pulse, 0)

    def test_soft_flashes_make_it_slower_and_softer(self):
        self.settings(soft_flashes=True)
        self.flash(101, 100.0)
        self.run_pulse(soft=True)
        levels = [st.brightness for st, _ in self.rec["a"].sent[:-1]]
        self.assertTrue(35 <= max(levels) <= 45)
        self.assertGreater(duration(True), duration(False))

    def test_a_soft_pulse_is_still_going_after_the_normal_length(self):
        self.settings(soft_flashes=True)
        self.flash(101, 100.0)
        self.att.tick(100.0)
        self.att.tick(101.7)
        self.assertTrue(self.att.active())
        self.att.tick(102.6)
        self.assertFalse(self.att.active())

    def test_a_dim_light_is_not_blasted(self):
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 10})
        self.flash(101, 100.0)
        self.run_pulse()
        top = max(st.brightness for st, _ in self.rec["a"].sent[:-1])
        self.assertTrue(20 <= top <= 25)

    def test_the_other_color_is_yours(self):
        self.settings(attention_color="#00ff64")
        self.flash(102, 100.0)
        self.run_pulse()
        self.assertEqual({st.color for st, _ in self.rec["a"].sent[:-1]}, {"#00ff64"})

    def test_a_damaged_color_setting_is_amber(self):
        self.settings(attention_color="banana")
        self.flash(102, 100.0)
        self.run_pulse()
        self.assertEqual({st.color for st, _ in self.rec["a"].sent[:-1]}, {"#ffb000"})


class OnBattery(Setup):
    """On battery the PC's lights have a ceiling, but a light that shows a pulse or a glow keeps its brightness (battery.py
    looks at who shows what): so battery.py is told the moment a pulse or a glow starts or ends, not at its next look."""

    def setUp(self):
        super().setUp()
        self.look = self.m.battery._wake
        self.look.clear()

    def test_a_pulse_that_starts_and_ends_wakes_the_battery_each_time(self):
        self.assertTrue(self.flash(101, 100.0))
        self.assertTrue(self.look.is_set())
        self.assertGreater(self.m.battery._recheck, 0.0)           # (and again a moment later, when the light has really changed)
        self.look.clear()
        self.run_pulse()
        self.assertEqual(self.att.painted, frozenset())
        self.assertTrue(self.look.is_set())

    def test_a_pulse_asked_for_by_a_command_does_too(self):
        self.att.notify("#ff8a1f", None, 1, now=200.0)
        self.assertTrue(self.look.is_set())
        self.look.clear()
        self.att.release()
        self.assertTrue(self.look.is_set())

    def test_a_glow_that_starts_and_ends_wakes_it_too(self):
        self.settings(attention_lights="light:b", attention_glow=True, attention_glow_light="a")
        self.flash(101, 100.0)
        self.run_pulse()
        self.assertEqual(self.att.painted, {"a"})
        self.look.clear()
        self.att.on_message(HSHELL_WINDOWACTIVATED, 101)           # (the program came to the front: the glow ends)
        self.assertEqual(self.att.painted, frozenset())
        self.assertTrue(self.look.is_set())

    def test_nothing_changing_wakes_nothing(self):
        self.att.tick(100.0)
        self.assertFalse(self.look.is_set())

    def test_a_pulse_on_a_light_shows_at_full_on_battery(self):
        from glowstage.battery import BatteryEase, Power
        low = Power(True, False, 64)
        b = self.m.battery = BatteryEase(self.m, power=lambda: low, threaded=False)
        self.settings(battery_ease=True, battery_level=0, battery_pause=True, battery_low=0)
        for dev in self.devs.values():
            dev.group = "pc"
        b.check()
        self.assertEqual(self.devs["a"].cap, 0)                    # (the ceiling: off, at level 0)
        self.flash(101, 100.0)
        b.check()                                                  # (what its thread does when it is woken)
        self.assertEqual({d.cap for d in self.devs.values()}, {None})
        self.run_pulse()
        b.check()
        self.assertEqual({d.cap for d in self.devs.values()}, {0})
        b.stop()


class Rules(Setup):
    def test_once_per_program_every_twenty_seconds(self):
        self.assertTrue(self.flash(101, 100.0))
        self.run_pulse()
        self.assertFalse(self.flash(101, 105.0))
        self.assertFalse(self.flash(101, 119.0))
        self.assertTrue(self.flash(101, 120.5))

    def test_another_program_may_pulse_after_the_first_is_done(self):
        self.assertTrue(self.flash(101, 100.0))
        self.assertFalse(self.flash(105, 100.2))        # (a pulse is still going: one at a time)
        self.run_pulse()
        self.assertTrue(self.flash(105, 102.0))

    def test_a_refused_flash_does_not_use_up_the_turn(self):
        self.kind = "game"
        self.assertFalse(self.flash(101, 100.0))
        self.kind = None
        self.assertTrue(self.flash(101, 100.5))

    def test_never_for_glowstage_itself(self):
        self.assertFalse(self.flash(103, 100.0))
        self.assertFalse(self.flash(104, 100.0))          # (any program of this process)
        self.assertEqual(self.att.painted, frozenset())
        self.assertFalse(self.att.flashed("", 0, 0, 100.0))

    def test_off_means_nothing_happens(self):
        self.settings(attention=False)
        self.assertFalse(self.flash(101, 100.0))
        self.att.on_message(HSHELL_FLASH, 101)
        self.assertFalse(self.att.active())
        self.assertEqual(sum(len(r.sent) for r in self.rec.values()), 0)

    def test_locked_lights_are_passed_by(self):
        self.m.config.data["locked"] = ["a"]
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"b", "c"})
        self.run_pulse()
        self.assertEqual(self.rec["a"].sent, [])

    def test_the_bedside_lamp_ok_to_wake_holds_is_passed_by(self):
        """A child's lamp at night: no program's pulse, no countdown and no /do/flash goes on it."""
        with mock.patch.object(self.m.oktowake, "held_ids", return_value={"b"}):
            self.flash(101, 100.0)
            self.assertEqual(self.att.painted, {"a", "c"})
            self.run_pulse()
            self.assertEqual(self.rec["b"].sent, [])
            self.att.notify("#ff8a1f", None, 1, now=200.0)
            self.assertNotIn("b", self.att.painted)

    def test_lights_that_are_off_stay_off(self):
        self.m.states["b"] = LightState.from_dict({"on": False})
        self.flash(101, 100.0)
        self.run_pulse()
        self.assertEqual(self.rec["b"].sent, [])
        self.assertGreater(len(self.rec["a"].sent), 5)

    def test_lights_that_are_offline_are_passed_by(self):
        self.devs["c"].online = False
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"a", "b"})

    def test_hidden_lights_are_passed_by(self):
        self.m.config["hidden"].append("c")
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"a", "b"})

    def test_nothing_while_the_light_show_runs(self):
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "music_show"})
        self.assertFalse(self.flash(101, 100.0))

    def test_the_show_starting_during_a_pulse_hands_the_lights_back(self):
        self.flash(101, 100.0)
        self.att.tick(100.0)
        self.m.states["b"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "music_show"})
        self.att.tick(100.3)
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])

    def test_not_while_a_game_runs_full_screen(self):
        self.kind = "game"
        self.assertFalse(self.flash(101, 100.0))
        self.kind = "video"                      # (a video isn't a game)
        self.assertTrue(self.flash(101, 100.0))

    def test_unless_you_switched_that_off(self):
        self.settings(attention_full_screen=False)
        self.kind = "game"
        self.assertTrue(self.flash(101, 100.0))

    def test_a_game_check_that_fails_does_not_stop_the_pulse(self):
        def broken():
            raise OSError("no")
        self.att._full_screen = broken
        self.assertTrue(self.flash(101, 100.0))

    def test_the_night_limit_still_applies(self):
        # the pulse is an ordinary plain color on the light: Device.apply and the worker cap it
        from glowstage.manager import solid
        self.flash(101, 100.0)
        self.att.tick(100.375)
        st = self.rec["a"].sent[-1][0]
        self.assertLessEqual(max(solid(st, 10)), max(solid(st, None)))
        self.assertAlmostEqual(max(solid(st, 10)) / 255, 0.1, places=1)

    def test_a_light_you_change_meanwhile_is_let_go_and_not_painted_over(self):
        self.flash(101, 100.0)
        self.att.tick(100.0)
        mine = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000", "brightness": 50})
        self.m.states["a"] = mine                          # (the user picks a color)
        before = len(self.rec["a"].sent)
        self.run_pulse(100.1)
        self.assertEqual(len(self.rec["a"].sent), before)  # (not one more: its new state isn't overwritten)
        self.assertNotIn("a", self.att.painted)

    def test_a_change_that_lands_between_the_check_and_the_send_is_not_painted_over(self):
        """The step found the light as it was; your change came in just before the color went out.
        The color only goes when the state is still the one the pulse was made for."""
        self.flash(101, 100.0)
        found = self.m.states["a"]
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000"})
        before = len(self.rec["a"].sent)
        self.assertFalse(self.att._send("a", "#5865f2", 60, expected=found))
        self.assertEqual(len(self.rec["a"].sent), before)
        self.assertTrue(self.att._send("a", None))           # (giving back is always allowed)

    def test_a_light_that_gets_locked_meanwhile_gets_its_own_state_back(self):
        self.flash(101, 100.0)
        self.att.tick(100.0)
        self.m.config.data["locked"] = ["a"]
        self.att.tick(100.2)
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])
        self.assertNotIn("a", self.att.painted)

    def test_turning_it_off_during_a_pulse_gives_everything_back(self):
        self.flash(101, 100.0)
        self.att.tick(100.0)
        self.settings(attention=False)
        self.att.changed()
        self.assertEqual(self.att.painted, frozenset())
        for name in "abc":
            self.assertIs(self.rec[name].sent[-1][0], self.m.states[name])
        self.assertGreaterEqual(self.hook.stops, 1)

    def test_stopping_the_app_gives_everything_back(self):
        self.settings(attention_glow=True, attention_glow_light="a")
        self.flash(101, 100.0)
        self.run_pulse()
        self.att.stop()
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])

    def test_a_step_that_fails_still_gives_the_lights_back(self):
        self.flash(101, 100.0)
        self.att.tick(100.0)
        calls = []

        def broken(now):
            calls.append(now)
            raise RuntimeError("boom")
        self.att._step = broken
        self.att.release()                                  # (what the thread does when a step fails)
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])


class WhichLights(Setup):
    def setUp(self):
        super().setUp()
        self.m.config.data["groups"] = [{"name": "Desk", "ids": ["a", "b"]}]

    def test_all_lights_is_the_default(self):
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"a", "b", "c"})

    def test_a_group(self):
        self.settings(attention_lights="group:Desk")
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"a", "b"})

    def test_one_light(self):
        self.settings(attention_lights="light:c")
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"c"})

    def test_a_locked_light_chosen_on_its_own_is_still_passed_by(self):
        self.settings(attention_lights="light:c")
        self.m.config.data["locked"] = ["c"]
        self.assertFalse(self.flash(101, 100.0))

    def test_a_group_or_light_that_is_gone_means_all(self):
        self.settings(attention_lights="group:Bed")
        self.assertEqual(self.att.pick(), "")
        self.settings(attention_lights="light:zzz")
        self.assertEqual(self.att.pick(), "")
        self.flash(101, 100.0)
        self.assertEqual(self.att.painted, {"a", "b", "c"})


class Glowing(Setup):
    def setUp(self):
        super().setUp()
        self.settings(attention_lights="light:b", attention_glow=True, attention_glow_light="a")

    def after_pulse(self):
        self.flash(101, 100.0)
        self.run_pulse()
        return 100.0 + duration(False) + 0.5

    def test_one_light_keeps_a_dim_glow_after_the_pulse(self):
        self.after_pulse()
        last, _ = self.rec["a"].sent[-1]
        self.assertEqual((last.color, last.brightness, last.mode), ("#5865f2", 20, "color"))
        self.assertEqual(self.att.painted, {"a"})
        self.assertIs(self.rec["b"].sent[-1][0], self.m.states["b"])        # (the pulsed light went back)
        self.assertEqual(self.rec["c"].sent, [])

    def test_the_glow_light_may_be_the_pulsed_one_and_goes_straight_to_the_glow(self):
        self.settings(attention_lights="light:a")
        self.after_pulse()
        last, _ = self.rec["a"].sent[-1]
        self.assertEqual((last.color, last.brightness), ("#5865f2", 20))
        self.assertNotIn(self.m.states["a"], [st for st, _ in self.rec["a"].sent[-3:]])

    def test_it_ends_when_that_program_comes_to_the_front(self):
        self.after_pulse()
        self.att.on_message(HSHELL_WINDOWACTIVATED, 102)               # (another program: no)
        self.assertEqual(self.att.painted, {"a"})
        self.att.on_message(HSHELL_WINDOWACTIVATED, 101)
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])

    def test_or_another_window_of_the_same_program(self):
        self.after_pulse()
        self.windows[110] = ("Discord.exe", 900)
        self.att.on_message(HSHELL_RUDEAPPACTIVATED, 110)
        self.assertEqual(self.att.painted, frozenset())

    def test_or_ten_minutes_pass(self):
        t = self.after_pulse()
        self.att.tick(t + 300)
        self.assertEqual(self.att.painted, {"a"})
        self.att.tick(100.0 + duration(False) + attention.GLOW_SECONDS + 1)
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])

    def test_without_the_checkbox_there_is_no_glow(self):
        self.settings(attention_glow=False)
        self.after_pulse()
        self.assertEqual(self.att.painted, frozenset())
        self.assertEqual(self.rec["a"].sent, [])

    def test_no_glow_light_chosen_means_no_glow(self):
        self.settings(attention_glow_light="")
        self.after_pulse()
        self.assertEqual(self.att.painted, frozenset())

    def test_a_glow_light_that_is_off_or_locked_gets_no_glow(self):
        self.m.config.data["locked"] = ["a"]
        self.after_pulse()
        self.assertEqual(self.rec["a"].sent, [])

    def test_a_glow_light_that_you_change_is_let_go(self):
        t = self.after_pulse()
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000"})
        n = len(self.rec["a"].sent)
        self.att.tick(t + 1)
        self.assertEqual(len(self.rec["a"].sent), n)
        self.assertEqual(self.att.painted, frozenset())

    def test_a_glow_light_that_gets_locked_gets_its_state_back(self):
        t = self.after_pulse()
        self.m.config.data["locked"] = ["a"]
        self.att.tick(t + 1)
        self.assertIs(self.rec["a"].sent[-1][0], self.m.states["a"])
        self.assertEqual(self.att.painted, frozenset())

    def test_the_stream_skips_the_glowing_light(self):
        self.devs["a"].streaming = True
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.after_pulse()
        self.assertNotIn("a", {d.id for d, _ in self.m.stream_targets()})

    def test_a_new_flash_moves_the_glow_to_the_new_color(self):
        self.after_pulse()
        self.flash(105, 130.0)
        self.run_pulse(130.0)
        self.assertEqual(self.rec["a"].sent[-1][0].color, "#e01e5a")


class TheHook(Setup):
    def test_messages_end_to_end(self):
        self.att.on_message(HSHELL_FLASH, 105)
        self.assertEqual(self.att.painted, {"a", "b", "c"})
        self.att.tick(time.monotonic())
        self.assertEqual(self.rec["a"].sent[0][0].color, "#e01e5a")

    def test_an_unknown_window_or_message_is_ignored(self):
        self.att.on_message(HSHELL_FLASH, 999)
        self.att.on_message(1, 101)
        self.assertEqual(self.att.painted, frozenset())

    def test_a_message_that_goes_wrong_never_raises(self):
        def broken(hwnd):
            raise OSError("gone")
        self.att._programs = broken
        self.att.on_message(HSHELL_FLASH, 101)

    def test_switching_it_on_starts_listening(self):
        self.settings(attention=True)
        self.att.changed()
        self.assertEqual(self.hook.starts, 1)
        self.assertFalse(self.att.failed)
        self.assertTrue(self.att._thread.is_alive())
        self.att.changed()
        self.assertEqual(self.hook.starts, 1)            # (already listening)

    def test_windows_refusing_the_hook_means_it_quietly_does_nothing(self):
        self.hook.ok = False
        self.att.changed()
        self.assertTrue(self.att.failed)
        self.assertIn("refused", self.att.summary())
        self.assertEqual(self.att.describe()["failed"], True)
        self.assertEqual(self.att.painted, frozenset())     # (no message ever comes: nothing is taken)
        self.settings(attention=False)
        self.att.changed()
        self.assertFalse(self.att.failed)

    def test_the_real_hook_refusing_does_not_raise(self):
        # (the real class with a window that can't be made: nothing is created, nothing raises)
        hook = attention.ShellHook(lambda w, l: None)
        real = attention._user32
        attention._user32 = lambda: (_ for _ in ()).throw(OSError("no"))
        saved = dict(attention._window_class)
        attention._window_class.clear()
        try:
            with self.assertLogs("glowstage.attention", level="WARNING") as logs:
                self.assertFalse(hook.start())
            self.assertEqual(len(logs.records), 1)
            hook.stop()
        finally:
            attention._user32 = real
            attention._window_class.update(saved)

    def test_the_manager_makes_and_stops_it(self):
        self.assertIsInstance(DeviceManager(Config(Path(self.tmp.name) / "other.json")).attention, Attention)


class Wiring(Setup):
    def test_through_the_api(self):
        self.m.config.data["groups"] = [{"name": "Desk", "ids": ["a"]}]
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        s = self.m.config["settings"]
        self.assertTrue(api.set_setting("attention", 1)["ok"])
        self.assertIs(s["attention"], True)
        self.assertTrue(api.set_setting("attention_lights", "group:desk")["ok"])
        self.assertEqual(s["attention_lights"], "group:Desk")
        self.assertTrue(api.set_setting("attention_lights", "light:b")["ok"])
        self.assertFalse(api.set_setting("attention_lights", "group:Bed")["ok"])
        self.assertFalse(api.set_setting("attention_lights", "light:zzz")["ok"])
        self.assertEqual(s["attention_lights"], "light:b")
        self.assertTrue(api.set_setting("attention_lights", "")["ok"])
        self.assertTrue(api.set_setting("attention_color", "#00FF64")["ok"])
        self.assertEqual(s["attention_color"], "#00ff64")
        self.assertFalse(api.set_setting("attention_color", "green")["ok"])
        self.assertTrue(api.set_setting("attention_glow", True)["ok"])
        self.assertTrue(api.set_setting("attention_glow_light", "a")["ok"])
        self.assertFalse(api.set_setting("attention_glow_light", "nothing")["ok"])
        self.assertEqual(s["attention_glow_light"], "a")
        self.assertTrue(api.set_setting("attention_full_screen", 0)["ok"])
        self.assertIs(s["attention_full_screen"], False)

    def test_the_defaults(self):
        s = Config(Path(self.tmp.name) / "fresh.json")["settings"]
        self.assertEqual((s["attention"], s["attention_lights"], s["attention_color"], s["attention_glow"],
                          s["attention_glow_light"], s["attention_full_screen"]),
                         (False, "", "#ffb000", False, "", True))

    def test_the_window_gets_the_description(self):
        d = self.att.describe()
        self.assertTrue(d["on"])
        self.assertEqual(d["color"], "#ffb000")
        self.assertIn("Discord", [p["name"] for p in d["programs"]])
        self.assertTrue(self.att.summary().startswith("on ("))
        self.settings(attention=False)
        self.assertEqual(self.att.summary(), "off")

    def test_the_report_lists_it(self):
        from glowstage import diagnostics
        import inspect
        self.assertIn("m.attention.summary()", inspect.getsource(diagnostics))


if __name__ == "__main__":
    unittest.main()
