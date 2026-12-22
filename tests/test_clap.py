"""Clap twice to switch the lights (clap.py).

The detector is fed PCM made here with numpy (claps, voices, slams, noise, a drum loop); no real microphone is ever
opened: the thread tests hand the listening thread a scripted microphone, a fake model and a recorder for the pulses.
The manager is a real one with fake lights and a temp settings file (no OpenRGB, Razer, SteelSeries or network)."""

import datetime
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import numpy as np

from glowstage import api as api_module, clap, night, overview
from glowstage.api import Api
from glowstage.clap import (COOLDOWN, MAX_GAP, MIN_GAP, QUIET_BEFORE, WARMUP, ClapDetector, ClapSwitch, clean_lights, clean_settings,
                            stored)
from glowstage.config import DEFAULTS, Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.sound_alerts import MUSIC_WAIT, SoundAlerts, class_names
from glowstage.tray import tray_lines

R = 48000
UI = Path(__file__).parent.parent / "glowstage" / "ui"
SRC = Path(__file__).parent.parent / "glowstage"
NAMES = class_names()


# ---- sound made here --------------------------------------------------------------------------

def burst(rng, amp=0.5, dur=0.03, tau=0.008):
    """One clap: a short burst of noise that dies away fast."""
    n = int(R * dur)
    t = np.arange(n) / R
    return (rng.normal(0, 1, n) * np.exp(-t / tau) * amp).astype(np.float32)


def room(seconds, bg=0.003, seed=1):
    return np.random.default_rng(seed).normal(0, bg, int(R * seconds)).astype(np.float32)


def add(x, at, y):
    i = int(R * at)
    x[i:i + len(y)] += y[:max(0, len(x) - i)]
    return x


def claps(times, amp=0.5, bg=0.003, tail=3.0, seed=1, lead=0.0):
    """A quiet room with a clap at each time (seconds)."""
    rng = np.random.default_rng(seed + 100)
    x = room(max(times) + tail, bg, seed)
    for t in times:
        add(x, t + lead, burst(rng, amp))
    return x


def voice(seconds, f0=140.0, amp=0.5, attack=0.025, hold=0.1, decay=0.04):
    """One syllable of a voice: the harmonics of f0 up to 4 kHz under a soft-started envelope."""
    t = np.arange(int(R * seconds)) / R
    wave = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, int(4000 / f0)))
    env = np.minimum(1.0, t / attack) * np.where(t < attack + hold, 1.0, np.exp(-(t - attack - hold) / decay))
    return (wave * env * amp / 2).astype(np.float32)


def slam(rng, amp=0.8, seconds=0.5):
    """A door slam: a low thump with rattle on top, going on for a good fraction of a second."""
    t = np.arange(int(R * seconds)) / R
    thump = np.sin(2 * np.pi * 70 * t) * np.exp(-t / 0.12)
    rattle = rng.normal(0, 0.15, len(t)) * np.exp(-t / 0.15)
    return ((thump + rattle) * amp).astype(np.float32)


def heard(x, chunk=4800, hold=None, rate=R):
    """The times (seconds of sound) at which the detector said two claps, the sound fed `chunk` samples at a time."""
    d = ClapDetector(rate)
    out = []
    for i in range(0, len(x), chunk):
        if d.feed(x[i:i + chunk], hold=bool(hold and hold(i / rate))):
            out.append(round(d.t, 2))
    return out


# ---- the detector -----------------------------------------------------------------------------

class TwoClaps(unittest.TestCase):
    def test_two_claps_at_various_spacings_and_levels_are_heard_once(self):
        for gap in (MIN_GAP + 0.01, 0.3, 0.45, 0.6, 0.75, MAX_GAP - 0.01):
            for amp in (0.15, 0.3, 0.6, 0.95):
                with self.subTest(gap=gap, amp=amp):
                    got = heard(claps([2.0, 2.0 + gap], amp=amp))
                    self.assertEqual(len(got), 1, got)
                    self.assertLess(got[0], 2.0 + gap + 1.2)           # (a moment after the second clap, not seconds)

    def test_it_doesnt_matter_how_the_sound_arrives(self):
        x = claps([2.0, 2.4])
        for chunk in (4800, 1000, 333, 241, 17, 48000):
            with self.subTest(chunk=chunk):
                self.assertEqual(len(heard(x, chunk)), 1)

    def test_a_slightly_noisy_room_and_a_loud_one(self):
        self.assertEqual(len(heard(claps([2.0, 2.5], amp=0.6, bg=0.02))), 1)
        self.assertEqual(len(heard(claps([2.0, 2.5], amp=0.9, bg=0.05))), 1)

    def test_the_clapping_must_be_two_not_one_or_three(self):
        self.assertEqual(heard(claps([2.0])), [])
        self.assertEqual(heard(claps([2.0, 2.4, 2.8])), [])                 # three in a row are not two
        self.assertEqual(heard(claps([2.0, 2.3, 2.8])), [])                 # (not even at an uneven pace)
        self.assertEqual(heard(claps([2.0, 2.4, 2.8, 3.2])), [])
        self.assertEqual(heard(claps([2.0, 2.4, 3.2])), [])                 # (the third, the slowest, still inside the wait)
        self.assertEqual(heard(claps([2.0, 2.25, 2.7])), [])                # (a quick pair and a third one soon after)

    def test_two_claps_too_close_or_too_far_apart_are_not_two_claps(self):
        self.assertEqual(heard(claps([2.0, 2.1])), [])
        self.assertEqual(heard(claps([2.0, 2.0 + MIN_GAP - 0.04])), [])
        self.assertEqual(heard(claps([2.0, 3.1])), [])
        self.assertEqual(heard(claps([2.0, 2.0 + MAX_GAP + 0.3])), [])

    def test_a_third_clap_far_enough_away_is_a_new_beginning_and_needs_its_own_second(self):
        got = heard(claps([2.0, 2.4, 8.0], tail=4.0))
        self.assertEqual(len(got), 1)                                       # (the first pair only)
        self.assertEqual(len(heard(claps([2.0, 2.4, 8.0, 8.4], tail=4.0))), 2)

    def test_it_needs_quiet_before_the_first_clap(self):
        rng = np.random.default_rng(5)
        x = claps([3.0, 3.4])
        add(x, 2.5, slam(rng))                                               # (a slam half a second before the pair)
        self.assertEqual(heard(x), [])
        y = claps([3.0, 3.4])
        add(y, 1.4, slam(rng))                                               # (the same slam, over a second before it, is over)
        self.assertEqual(len(heard(y)), 1)
        self.assertGreater(QUIET_BEFORE, MAX_GAP)

    def test_the_first_second_only_learns_the_room(self):
        self.assertEqual(heard(claps([0.2, 0.6], tail=3.0)), [])
        self.assertGreaterEqual(WARMUP, 1.0)
        self.assertEqual(len(heard(claps([1.3, 1.7], tail=3.0))), 1)

    def test_noise_around_the_claps_cancels_them(self):
        rng = np.random.default_rng(7)
        # continuous noise from before the claps to after them, as loud as the claps themselves
        x = claps([3.0, 3.4], amp=0.5, bg=0.003, tail=4.0)
        add(x, 1.5, rng.normal(0, 0.2, int(R * 4.0)).astype(np.float32))
        self.assertEqual(heard(x), [])
        # noise that starts right after the second clap
        y = claps([3.0, 3.4], amp=0.5, tail=4.0)
        add(y, 3.6, rng.normal(0, 0.2, int(R * 1.5)).astype(np.float32))
        self.assertEqual(heard(y), [])
        # noise that was there before the first clap and stops
        z = claps([4.0, 4.4], amp=0.5, tail=4.0)
        add(z, 2.0, rng.normal(0, 0.2, int(R * 0.8)).astype(np.float32))
        self.assertEqual(len(heard(z)), 1)                                   # (over a second before the claps: it is the same room again)
        w = claps([3.4, 3.8], amp=0.5, tail=4.0)
        add(w, 2.0, rng.normal(0, 0.2, int(R * 0.8)).astype(np.float32))
        self.assertEqual(heard(w), [])                                       # (over 0.6 s before the claps: not quiet yet)

    def test_a_clap_pair_inside_a_room_that_is_just_as_loud_is_not_heard(self):
        rng = np.random.default_rng(9)
        x = room(8.0, bg=0.25, seed=3)                                      # (a very loud room: a party, a vacuum cleaner)
        for t in (5.0, 5.4):
            add(x, t, burst(rng, amp=0.6))
        self.assertEqual(heard(x), [])

    def test_a_voice_is_not_a_clap(self):
        x = room(6.0)
        for t in (2.0, 2.4):
            add(x, t, voice(0.2))                                            # (two loud syllables 0.4 s apart)
        self.assertEqual(heard(x), [])
        y = room(8.0)
        for k, t in enumerate((2.0, 2.35, 2.7, 3.1, 3.5)):
            add(y, t, voice(0.25, f0=110 + 30 * k, amp=0.9))
        self.assertEqual(heard(y), [])
        z = room(6.0)
        for t in (2.0, 2.5):
            add(z, t, voice(0.1, f0=200, attack=0.002, hold=0.03, decay=0.01, amp=0.9))   # (a short, sharp "t" in speech: low tones, not a clap)
        self.assertEqual(heard(z), [])

    def test_a_door_slam_is_not_a_clap(self):
        rng = np.random.default_rng(11)
        one = room(6.0)
        add(one, 2.0, slam(rng))
        self.assertEqual(heard(one), [])
        two = room(6.0)
        add(two, 2.0, slam(rng))
        add(two, 2.5, slam(rng))
        self.assertEqual(heard(two), [])
        loud_noise = room(6.0)
        add(loud_noise, 2.0, rng.normal(0, 0.5, int(R * 0.5)).astype(np.float32))   # (half a second of loud hiss: one long transient)
        add(loud_noise, 2.9, rng.normal(0, 0.5, int(R * 0.5)).astype(np.float32))
        self.assertEqual(heard(loud_noise), [])

    def test_a_drum_loop_is_not_two_claps(self):
        rng = np.random.default_rng(13)
        x = room(14.0)
        for k in range(24):                                                  # (snares every half second for twelve seconds)
            add(x, 1.5 + 0.5 * k, burst(rng, amp=0.5))
        self.assertEqual(heard(x), [])
        y = room(14.0)
        for k in range(10):                                                  # (slower: every 0.85 s)
            add(y, 1.5 + 0.85 * k, burst(rng, amp=0.5))
        self.assertEqual(heard(y), [])

    def test_while_something_that_must_not_be_a_clap_goes_on_nothing_is_heard(self):
        x = claps([3.0, 3.4])
        self.assertEqual(heard(x, hold=lambda t: 2.5 < t < 4.0), [])         # (music from the PC while they clap)
        self.assertEqual(len(heard(x, hold=lambda t: t < 1.8)), 1)           # (music that stopped more than a second before they started)
        self.assertEqual(heard(x, hold=lambda t: t < 2.5), [])               # (music that stopped half a second before: not quiet yet)
        self.assertEqual(heard(x, hold=lambda t: 3.15 < t < 3.35), [])       # (a hold between the two claps drops the first)

    def test_it_follows_the_rooms_background_level(self):
        quiet_then_loud = claps([2.0, 2.4], amp=0.15)
        self.assertEqual(len(heard(quiet_then_loud)), 1)
        # the same soft claps, in a room that has become louder for a long while: no longer "loud for this room"
        rng = np.random.default_rng(15)
        x = room(16.0, bg=0.003)
        add(x, 4.0, rng.normal(0, 0.05, int(R * 12.0)).astype(np.float32))
        for t in (14.0, 14.4):
            add(x, t, burst(rng, amp=0.15))
        self.assertEqual(heard(x), [])
        d = ClapDetector()
        d.feed(room(3.0, bg=0.003))
        low = d.threshold()
        d.feed(room(6.0, bg=0.05))
        self.assertGreater(d.threshold(), low * 3)                           # (it rose with the room ...)
        d.feed(room(6.0, bg=0.003))
        self.assertLess(d.threshold(), low * 3)                              # (... and fell with it)
        # and a room that is very quiet doesn't make a soft hiss a clap
        self.assertGreaterEqual(low, clap.ABS_MIN)

    def test_what_a_microphone_could_hand_over(self):
        d = ClapDetector()
        d.feed(np.array([], dtype=np.float32))
        d.feed(np.full(1000, np.nan, dtype=np.float32))
        d.feed(np.full(1000, np.inf, dtype=np.float32))
        d.feed(np.zeros((480, 1), dtype=np.float32))                          # (a column of samples)
        self.assertEqual(d.feed(np.zeros(48000, dtype=np.float32)), 0)
        self.assertEqual(len(heard(claps([2.0, 2.4]) * 1.0)), 1)
        self.assertEqual(heard(np.zeros(R * 5, dtype=np.float32)), [])         # (digital silence)

    def test_the_other_rates(self):
        for rate in (16000, 44100):
            with self.subTest(rate=rate):
                rng = np.random.default_rng(3)
                n = int(rate * 6)
                x = rng.normal(0, 0.003, n).astype(np.float32)
                for t in (2.0, 2.4):
                    m = int(rate * 0.03)
                    x[int(rate * t):int(rate * t) + m] += (rng.normal(0, 1, m) * np.exp(-np.arange(m) / rate / 0.008) * 0.5).astype(np.float32)
                self.assertEqual(len(heard(x, rate=rate)), 1)


class Cooldown(unittest.TestCase):
    def test_after_it_acts_it_waits_a_few_seconds(self):
        x = claps([2.0, 2.4, 4.0, 4.4, 8.5, 8.9], tail=3.0)
        got = heard(x)
        self.assertEqual(len(got), 2, got)                                   # (the pair at 4.0 comes inside the wait: not heard)
        self.assertGreater(got[1] - got[0], COOLDOWN)

    def test_a_pair_right_after_the_wait_is_heard(self):
        got = heard(claps([2.0, 2.4, 7.5, 7.9], tail=3.0))
        self.assertEqual(len(got), 2)

    def test_a_microphone_that_starts_again_starts_fresh(self):
        d = ClapDetector()
        self.assertEqual(sum(d.feed(claps([2.0, 2.4])[i:i + 4800]) for i in range(0, R * 5, 4800)), 1)
        d.reset()
        self.assertEqual(d.floor, None)
        self.assertEqual(sum(d.feed(claps([2.0, 2.4])[i:i + 4800]) for i in range(0, R * 5, 4800)), 1)     # (no wait left over)


# ---- the settings -----------------------------------------------------------------------------

class Settings(unittest.TestCase):
    def test_the_default_is_off_and_the_rooms_lights(self):
        self.assertEqual(DEFAULTS["settings"]["clap"], {"on": False, "lights": "room"})
        self.assertEqual(stored(None), {"on": False, "lights": "room"})

    def test_what_is_missing_or_damaged_is_the_default(self):
        for junk in (None, 5, "x", [], {"on": None, "lights": 5}, {"lights": ""}, {"lights": "   "}):
            with self.subTest(junk=junk):
                got = stored(junk)
                self.assertEqual(set(got), {"on", "lights"})
                self.assertFalse(got["on"])
                self.assertEqual(got["lights"], "room")
        self.assertEqual(stored({"on": 1, "lights": "all"}), {"on": True, "lights": "all"})
        self.assertLessEqual(len(stored({"lights": "g" * 500})["lights"]), 80)

    def test_cleaning_a_change(self):
        groups = ["Desk", "Bed"]
        self.assertEqual(clean_settings({"on": True}, None, groups), {"on": True, "lights": "room"})
        self.assertEqual(clean_settings({"lights": "all"}, {"on": True, "lights": "room"}, groups), {"on": True, "lights": "all"})
        self.assertEqual(clean_settings({"lights": "group:desk"}, {}, groups)["lights"], "group:Desk")       # (in the name it has)
        self.assertEqual(clean_settings({"on": False}, {"on": True, "lights": "group:Bed"}, groups), {"on": False, "lights": "group:Bed"})
        self.assertEqual(clean_settings({"junk": 1}, {"on": True, "lights": "all"}, groups), {"on": True, "lights": "all"})

    def test_refused_changes(self):
        for bad in ("pc", "light:lamp", "group:Nope", "group:", "ALL!", 5, {}, ["room"], "x"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    clean_lights(bad, ["Desk"])
        for raw in (None, 5, "on", [], [("on", True)]):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    clean_settings(raw, {}, [])

    def test_the_calls_of_the_window(self):
        rig = Rig()
        rig.setUp()
        self.addCleanup(rig.tearDown)
        api = Api(NS(manager=rig.m, config=rig.config))
        self.assertTrue(api.set_clap({"on": True, "lights": "group:Mine"})["ok"])
        self.assertEqual(rig.config["settings"]["clap"], {"on": True, "lights": "group:Mine"})
        for bad in ({"lights": "group:Gone"}, {"lights": "pc"}, "on", 5, None):
            with self.subTest(bad=bad):
                got = api.set_clap(bad)
                self.assertFalse(got["ok"], got)
                self.assertNotRegex(got["error"], r"object|Traceback|NoneType")
        self.assertEqual(rig.config["settings"]["clap"], {"on": True, "lights": "group:Mine"})
        self.assertIn("clap", api_module.OWN_CALLS)                            # (set_setting leaves it to its own call)
        self.assertEqual(api.set_setting("clap", {"on": False})["ok"], False)
        self.assertEqual(rig.config["settings"]["clap"], {"on": True, "lights": "group:Mine"})

    def test_a_renamed_group_is_followed(self):
        rig = Rig()
        rig.setUp()
        self.addCleanup(rig.tearDown)
        rig.m.clap.configure({"on": True, "lights": "group:Mine"})
        rig.m.rename_group("Mine", "Mine too")
        self.assertEqual(rig.config["settings"]["clap"]["lights"], "group:Mine too")


# ---- the lights -------------------------------------------------------------------------------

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
    """A real manager with a fan and keys (the PC), and a lamp, a strip and a bedside light (the room)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.lights = {i: FakeLight(i, g) for i, g in (("fan", "pc"), ("keys", "pc"), ("lamp", "room"), ("strip", "room"), ("bed", "room"))}
        for d in self.lights.values():
            self.m._register(d)
        self.m.update(None, {"on": True, "mode": "color", "color": "#ffffff", "brightness": 80})
        self.m.create_group("Mine", ["fan", "lamp"])
        self.clap = self.m.clap
        # (switching clapping on starts the listening thread: it gets a microphone that isn't there, never the real one)
        self.m.soundalerts = SoundAlerts(self.m, scorer=lambda: (lambda wave: np.zeros(len(NAMES), dtype=np.float32)), opener=lambda source: None)

    def tearDown(self):
        self.config["settings"]["clap"]["on"] = False
        self.clap._test_until = 0.0
        self.m.soundalerts.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def on(self):
        return {i for i, st in self.m.states.items() if st.on}

    def set_on(self, *ids):
        self.m.update(None, {"on": False})
        self.m.update(list(ids), {"on": True})


class Toggle(Rig):
    def test_some_on_means_off_and_all_off_means_on(self):
        self.clap.configure({"on": True, "lights": "all"})
        self.assertEqual(self.clap.switch(), "off")
        self.assertEqual(self.on(), set())
        self.assertEqual(self.clap.switch(), "on")
        self.assertEqual(self.on(), set(self.lights))
        self.set_on("keys")                                                   # (one of five is on: that is "some are on")
        self.assertEqual(self.clap.switch(), "off")
        self.assertEqual(self.on(), set())

    def test_the_room_lights_only(self):
        self.clap.configure({"on": True, "lights": "room"})
        self.assertEqual(self.clap.switch(), "off")
        self.assertEqual(self.on(), {"fan", "keys"})                          # (the PC's lights are left alone)
        self.assertEqual(self.clap.switch(), "on")
        self.assertEqual(self.on(), set(self.lights))
        self.set_on("fan", "keys")                                            # (room lights all off, the PC's on: switch the room on)
        self.assertEqual(self.clap.switch(), "on")
        self.assertEqual(self.on(), set(self.lights))

    def test_one_group_only(self):
        self.clap.configure({"on": True, "lights": "group:mine"})
        self.assertEqual(self.clap.pick(), "group:Mine")
        self.assertEqual(self.clap.switch(), "off")
        self.assertEqual(self.on(), {"keys", "strip", "bed"})
        self.assertEqual(self.clap.switch(), "on")
        self.assertEqual(self.on(), set(self.lights))
        self.set_on("keys", "strip")                                          # (the group is off, others are on)
        self.assertEqual(self.clap.switch(), "on")
        self.assertEqual(self.on(), {"keys", "strip", "fan", "lamp"})

    def test_a_light_you_leave_alone_stays_as_it_is_and_doesnt_count(self):
        self.m.set_locked("lamp", True)
        self.clap.configure({"on": True, "lights": "room"})
        self.assertEqual(self.clap.switch(), "off")
        self.assertEqual(self.on(), {"fan", "keys", "lamp"})                  # (the lamp stays on)
        self.assertEqual(self.clap.switch(), "on")                            # (the lamp that stays on doesn't keep the rest off)
        self.assertEqual(self.on(), set(self.lights))
        self.m.set_locked("lamp", False)
        self.m.set_locked("strip", True)
        self.m.set_locked("bed", True)
        self.m.set_locked("lamp", True)
        self.m.update(["lamp", "strip", "bed"], {"on": False}, by_hand=True)
        self.assertEqual(self.clap.switch(), "")                              # (every room light is left alone: nothing to switch)
        self.assertEqual(self.on(), {"fan", "keys"})

    def test_a_group_that_is_all_left_alone_or_gone_does_nothing_and_says_so_quietly(self):
        self.clap.configure({"on": True, "lights": "group:Mine"})
        self.m.set_locked("fan", True)
        self.m.set_locked("lamp", True)
        before = dict(self.m.states)
        self.assertEqual(self.clap.switch(), "")
        self.assertEqual(self.m.states, before)
        self.config["settings"]["clap"]["lights"] = "group:Gone"              # (a hand-edited file)
        self.assertEqual(self.clap.pick(), "room")

    def test_with_no_room_light_the_rooms_lights_are_all_lights(self):
        self.clap.configure({"on": True, "lights": "room"})
        self.assertEqual(self.clap.pick(), "room")
        for i in ("lamp", "strip", "bed"):
            self.m.set_hidden(i, True)
        self.assertEqual(self.m.groups_present(), ("pc",))
        self.assertEqual(self.clap.pick(), "all")
        self.assertFalse(self.clap.describe()["hasRoom"])
        self.assertEqual(self.clap.describe()["lights"], "all")

    def test_it_is_one_change_like_a_tray_click_with_one_undo_step(self):
        self.clap.configure({"on": True, "lights": "room"})
        steps = len(self.m.undo_history()["steps"])
        self.clap.heard()
        self.assertEqual(self.on(), {"fan", "keys"})
        history = self.m.undo_history()["steps"]
        self.assertEqual(len(history), steps + 1)
        self.assertEqual(history[0]["what"], "Room lights off")
        self.assertTrue(self.m.undo())
        self.assertEqual(self.on(), set(self.lights))
        self.assertTrue(self.m.redo())
        self.assertEqual(self.on(), {"fan", "keys"})

    def test_it_shows_in_why_did_my_lights_change_as_done_by_a_clap(self):
        self.clap.configure({"on": True, "lights": "all"})
        self.clap.heard()
        top = self.m.change_log()[0]
        self.assertEqual(top["by"], "Clap")
        self.assertIn("off", top["what"].lower())
        self.clap.heard()
        top = self.m.change_log()[0]
        self.assertEqual((top["by"], top["what"].lower().endswith("on")), ("Clap", True), top)

    def test_it_goes_the_way_a_tray_click_goes(self):
        for pick, name in (("all", "set_power_all"), ("room", "set_power_group")):
            with self.subTest(pick=pick), mock.patch.object(self.m, name) as spy:
                self.clap.configure({"on": True, "lights": pick})
                self.clap.switch()
                spy.assert_called_once()
        with mock.patch.object(self.m, "set_group_power") as spy:
            self.clap.configure({"on": True, "lights": "group:Mine"})
            self.clap.switch()
            spy.assert_called_once_with("Mine", False)

    def test_the_night_limit_still_applies(self):
        day = datetime.datetime(2026, 11, 28, 12).timestamp()
        late = datetime.datetime(2026, 11, 28, 23, 30).timestamp()
        with mock.patch.object(night, "time", NS(time=lambda: day)):
            self.m.night.configure(True, "23:00", "07:00", 30)
        self.assertTrue(self.m.night.tick(late))
        self.clap.configure({"on": True, "lights": "all"})
        self.clap.switch()
        self.clap.switch()
        for w in list(self.m.workers.values()):
            for _ in range(300):
                if not w.busy:
                    break
                threading.Event().wait(0.01)
        self.assertEqual(self.on(), set(self.lights))
        self.assertEqual(self.m.states["lamp"].brightness, 80)                # (your own brightness is kept)
        self.assertEqual(self.lights["lamp"].shown[-1], 30)                   # (what is sent is at the ceiling)

    def test_quiet_hours_dont_hold_it_back(self):
        self.config["settings"]["quiet_hours"] = {"on": True, "from": "00:00", "to": "23:59", "baby": True, "scripts": True, "same_as_night": False}
        self.clap.configure({"on": True, "lights": "all"})
        self.assertEqual(self.clap.heard(), "off")
        self.assertEqual(self.on(), set())

    def test_what_was_heard_is_told_to_the_window_but_a_test_switches_nothing(self):
        self.clap.configure({"on": False, "lights": "all"})
        self.assertIsNone(self.clap.describe()["heard"])
        self.clap.configure({"test": True})
        self.assertTrue(self.clap.describe()["testing"])
        self.assertEqual(self.clap.heard(), "")
        self.assertEqual(self.on(), set(self.lights))                         # (nothing switched)
        got = self.clap.describe()["heard"]
        self.assertTrue(got["recent"])
        self.assertRegex(got["at"], r"^\d\d:\d\d$")
        self.clap.configure({"test": False})
        self.assertFalse(self.clap.describe()["testing"])

    def test_a_test_with_the_switch_on_switches_nothing_either(self):
        # (Setup shows "Test" only while clapping is on: "the lights won't switch during the test" must hold then)
        self.clap.configure({"on": True, "lights": "all"})
        self.clap.configure({"test": True})
        self.assertEqual(self.clap.heard(), "")
        self.assertEqual(self.on(), set(self.lights))
        self.assertIsNotNone(self.clap.describe()["heard"])
        self.clap.configure({"test": False})
        self.assertEqual(self.clap.heard(), "off")                            # (and once the test is over it switches again)
        self.assertEqual(self.on(), set())

    def test_heard_stays_on_the_screen_briefly(self):
        t = [1000.0]
        self.clap._wall = lambda: t[0]
        self.clap.last = 1000.0
        self.assertTrue(self.clap.describe()["heard"]["recent"])
        t[0] += clap.RECENT + 1
        self.assertFalse(self.clap.describe()["heard"]["recent"])
        self.assertIsNotNone(self.clap.describe()["heard"]["at"])

    def test_a_test_ends_by_itself(self):
        now = [10.0]
        self.clap._clock = lambda: now[0]
        self.clap.configure({"test": True})
        self.assertTrue(self.clap.wanted())
        now[0] += clap.TEST_SECONDS + 1
        self.assertFalse(self.clap.wanted())

    def test_the_words_for_the_report_and_the_tooltip(self):
        self.assertEqual(self.clap.summary(), "off")
        self.assertEqual(self.clap.tip(), "")
        self.config["settings"]["clap"] = {"on": True, "lights": "room"}      # (set by hand: no listening thread starts)
        self.assertIn("on (room", self.clap.summary())
        self.assertEqual(self.clap.tip(), "Clap twice to switch the lights")
        m = NS(automations=NS(active=None, paused_until=lambda: 0), focus=NS(active=False), sleep=NS(active=False),
               night=NS(applied=None), openrgb=NS(status="connected"), devices={}, visible_ids=lambda: [], clap=self.clap)
        self.assertIn("Clap twice to switch the lights", tray_lines(m))
        self.clap.configure({"on": False})
        self.assertNotIn("Clap twice to switch the lights", tray_lines(m))


# ---- music ------------------------------------------------------------------------------------

class Music(Rig):
    def test_nothing_happens_while_the_pc_plays_music(self):
        self.clap.configure({"on": True, "lights": "all"})
        audio = self.m.engine.audio
        with mock.patch.object(audio, "pc_playing", return_value=True):
            self.assertTrue(self.clap.music())
            x = claps([2.0, 2.4])
            self.assertEqual(sum(self.clap.feed(x[i:i + 4800]) for i in range(0, len(x), 4800)), 0)
        self.assertEqual(self.on(), set(self.lights))
        x = claps([2.0, 2.4])
        self.assertEqual(sum(self.clap.feed(x[i:i + 4800]) for i in range(0, len(x), 4800)), 1)       # (the same claps, no music)
        self.assertEqual(self.on(), set())

    def test_the_light_shows_listener_knows_when_the_pc_plays(self):
        audio = self.m.engine.audio
        self.assertFalse(audio.pc_playing())                                  # (not listening: nothing is known)
        audio._wanted_until = time.monotonic() + 5
        audio._snap = {**audio._snap, "silent": False}
        self.assertTrue(audio.pc_playing())
        audio._snap = {**audio._snap, "silent": True}
        self.assertFalse(audio.pc_playing())
        audio._snap = {**audio._snap, "silent": False}
        audio.source = "default"                                              # (a microphone is the light show's input: that is the room, not the PC)
        self.assertFalse(audio.pc_playing())

    def test_music_heard_by_the_microphone_holds_it_back_for_a_moment(self):
        alerts = self.m.soundalerts
        self.assertFalse(self.clap.music())
        alerts._music_seen = (alerts._clock(), True)
        self.assertTrue(self.clap.music())
        alerts._music_seen = (alerts._clock() - MUSIC_WAIT - 1, True)
        self.assertFalse(self.clap.music())
        alerts._music_seen = (alerts._clock(), False)
        self.assertFalse(self.clap.music())

    def test_a_window_that_scores_as_music_is_remembered(self):
        scores = np.zeros(len(NAMES), dtype=np.float32)
        scores[NAMES.index("Music")] = 0.9
        alerts = self.m.soundalerts
        self.config["settings"]["sound_alerts"] = {"on": True, "mic": "default", "lights": "", "kinds": {}}
        alerts.window(np.full(15600, 0.05, dtype=np.float32), lambda w: scores, {}, NAMES.index("Music"), alerts._clock())
        self.assertTrue(alerts.music_heard())


# ---- the microphone is shared with sound alerts -----------------------------------------------

class PcmMic:
    """A microphone that plays a scripted sound, then the quiet of a room, and counts how often it is opened and read."""
    name, id = "Scripted microphone", "scripted"

    def __init__(self, sound):
        self.sound, self.at = sound, 0
        self.frames, self.opened, self.closed = 0, 0, 0
        self.lock = threading.Lock()

    def open(self):
        return self

    def __enter__(self):
        with self.lock:
            self.opened += 1
        return self

    def __exit__(self, *exc):
        with self.lock:
            self.closed += 1

    def record(self, frames):
        time.sleep(0.001)
        self.frames += frames
        out = self.sound[self.at:self.at + frames]
        self.at += frames
        if len(out) < frames:
            out = np.concatenate([out, room(1.0, seed=self.at)[:frames - len(out)]])
        return out.astype(np.float32)

    def still_right(self):
        return True


class Shared(Rig):
    def setUp(self):
        super().setUp()
        self.calls, self.loaded, self.opened = [], [], []
        self.m.attention = NS(notify=lambda color, ids=None, rounds=1: self.calls.append((color, ids, rounds)) or 1)
        self.mic = PcmMic(claps([1.6, 2.0], tail=2.0))
        self.hear = np.zeros(len(NAMES), dtype=np.float32)

        def load():
            self.loaded.append(1)
            return lambda wave: self.hear

        def open_(source):
            self.opened.append(source)
            return self.mic

        self.alerts = self.m.soundalerts = SoundAlerts(self.m, scorer=load, opener=open_)

    def tearDown(self):
        self.config["settings"]["sound_alerts"]["on"] = False
        self.config["settings"]["clap"]["on"] = False
        self.clap._test_until = 0.0
        self.alerts.stop()
        super().tearDown()

    def wait(self, test, timeout=8.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if test():
                return True
            time.sleep(0.01)
        return test()

    def test_clapping_alone_reads_the_microphone_without_a_model_and_switches_the_lights(self):
        self.clap.configure({"on": True, "lights": "all"})
        self.assertTrue(self.wait(lambda: self.clap.last is not None))
        self.assertTrue(self.wait(lambda: not self.on()))
        self.assertEqual(self.opened, ["default"])                            # (the microphone sound alerts would use)
        self.assertEqual(self.loaded, [])                                     # (no model for clapping)
        self.assertTrue(self.alerts.running())
        self.assertTrue(self.alerts.listening)
        self.assertEqual(self.clap.describe()["device"], "Scripted microphone")
        self.assertTrue(self.clap.describe()["listening"])
        self.assertEqual(self.calls, [])

    def test_both_read_the_one_capture(self):
        self.mic.sound = claps([2.5, 2.9], tail=2.0)
        self.hear = np.zeros(len(NAMES), dtype=np.float32)
        self.clap.configure({"on": True, "lights": "all"})
        self.assertTrue(self.wait(lambda: self.alerts.listening))
        self.alerts.configure({"on": True, "kinds": {"alarm": {"on": True}}})            # (sound alerts join while it is listening)
        self.hear = np.zeros(len(NAMES), dtype=np.float32)
        self.hear[NAMES.index("Fire alarm")] = 0.7
        self.assertTrue(self.wait(lambda: self.calls))                         # (the alert pulses ...)
        self.assertTrue(self.wait(lambda: self.clap.last is not None))         # (... and the claps are heard, from the same capture)
        self.assertEqual((self.mic.opened, self.opened), (1, ["default"]))
        self.assertEqual(self.loaded, [1])
        self.assertEqual(self.calls[0][2], 5)
        self.assertTrue(self.wait(lambda: not self.on()))

    def test_sound_alerts_and_clapping_started_together_open_the_microphone_once(self):
        self.alerts.configure({"on": True})
        self.clap.configure({"on": True, "lights": "all"})
        self.assertTrue(self.wait(lambda: self.alerts.listening))
        time.sleep(0.2)
        self.assertEqual((self.mic.opened, len(self.opened)), (1, 1))
        self.assertEqual(self.loaded, [1])

    def test_the_microphone_is_let_go_when_both_are_off(self):
        self.alerts.configure({"on": True})
        self.clap.configure({"on": True})
        self.assertTrue(self.wait(lambda: self.alerts.listening))
        self.alerts.configure({"on": False})
        time.sleep(0.2)
        self.assertTrue(self.alerts.running())                                 # (clapping still wants it)
        self.assertEqual(self.mic.closed, 0)
        self.assertTrue(self.wait(lambda: self.alerts._model is None))         # (the model is let go with sound alerts)
        self.clap.configure({"on": False})
        self.assertTrue(self.wait(lambda: not self.alerts.running()))
        self.assertEqual((self.mic.opened, self.mic.closed), (1, 1))
        self.assertFalse(self.alerts.listening)
        frames = self.mic.frames
        time.sleep(0.15)
        self.assertEqual(self.mic.frames, frames)                              # (nothing is read any more)
        self.assertEqual(self.alerts.device, "")

    def test_the_microphone_stays_for_sound_alerts_when_clapping_goes_off(self):
        self.alerts.configure({"on": True})
        self.clap.configure({"on": True})
        self.assertTrue(self.wait(lambda: self.alerts.listening))
        self.clap.configure({"on": False})
        time.sleep(0.2)
        self.assertTrue(self.alerts.running())
        self.assertEqual((self.mic.opened, self.mic.closed), (1, 0))
        self.alerts.configure({"on": False})
        self.assertTrue(self.wait(lambda: not self.alerts.running()))
        self.assertEqual((self.mic.opened, self.mic.closed), (1, 1))

    def test_nothing_is_open_while_both_are_off(self):
        self.alerts.start()
        self.alerts.changed()
        self.clap.configure({"on": False})
        time.sleep(0.15)
        self.assertFalse(self.alerts.running())
        self.assertEqual((self.opened, self.loaded, self.mic.opened), ([], [], 0))
        self.assertIsNone(self.alerts._thread)

    def test_the_test_listens_for_claps_without_switching_and_lets_the_microphone_go_after(self):
        self.clap.configure({"test": True})
        self.assertTrue(self.wait(lambda: self.clap.last is not None))
        self.assertEqual(self.on(), set(self.lights))
        self.assertEqual(self.loaded, [])
        self.clap.configure({"test": False})
        self.assertTrue(self.wait(lambda: not self.alerts.running()))
        self.assertEqual((self.mic.opened, self.mic.closed), (1, 1))

    def test_a_missing_microphone_is_waited_for_for_clapping_too(self):
        self.alerts._opener = lambda source: self.opened.append(source)
        self.clap.configure({"on": True})
        self.assertTrue(self.wait(lambda: self.alerts.missing))
        self.assertTrue(self.clap.describe()["missing"])
        self.assertFalse(self.clap.describe()["listening"])
        self.assertEqual(set(self.opened), {"default"})
        self.assertIn("isn't there", self.clap.summary())
        self.assertIn("missing", self.clap.tip())

    def test_a_model_that_is_missing_doesnt_stop_clapping(self):
        def load():
            raise FileNotFoundError("nope")
        self.alerts._load = load
        self.mic.sound = claps([1.6, 2.0], tail=2.0)
        self.clap.configure({"on": True, "lights": "all"})
        self.alerts.configure({"on": True})
        self.assertTrue(self.wait(lambda: self.alerts.error == "AI model not found"))
        self.assertTrue(self.wait(lambda: self.clap.last is not None or not self.on()))
        self.assertTrue(self.alerts.running())
        self.assertEqual(self.alerts.error, "AI model not found")
        self.alerts.configure({"on": False})                                   # (off and on again tries again)
        self.assertTrue(self.wait(lambda: self.alerts.error == ""))

    def test_a_detector_that_breaks_doesnt_end_the_listening(self):
        with mock.patch.object(self.clap.detector, "feed", side_effect=RuntimeError("broken")):
            self.alerts.configure({"on": True})
            self.clap.configure({"on": True})
            self.assertTrue(self.wait(lambda: self.mic.frames > 48000))
            self.assertTrue(self.alerts.running())
            self.assertTrue(self.alerts.listening)


# ---- the window, Ctrl+K and the rest ----------------------------------------------------------

class Words(Rig):
    def test_what_is_switched_on_says_it(self):
        self.assertNotIn("clap", [i["id"] for i in overview.automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12))])
        self.config["settings"]["clap"] = {"on": True, "lights": "room"}
        got = {i["id"]: i for i in overview.automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12))}["clap"]
        self.assertEqual(got["title"], "Clap twice")
        self.assertEqual(got["go"], "clap")
        self.assertEqual(got["detail"], "Two claps switch the room's lights off when any are on, and on when all are off.")
        self.config["settings"]["clap"] = {"on": True, "lights": "all"}
        self.assertIn("all your lights", self.detail())
        self.config["settings"]["clap"] = {"on": True, "lights": "group:Mine"}
        self.assertIn("the group Mine", self.detail())

    def detail(self):
        items = overview.automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12))
        return next(i for i in items if i["id"] == "clap")["detail"]

    def test_damaged_settings_never_break_the_list(self):
        for junk in (None, 5, "x", [], {"on": True, "lights": 5}, {"on": True, "lights": None}):
            with self.subTest(junk=junk):
                self.config["settings"]["clap"] = junk
                self.assertIsInstance(overview.automatic_overview(self.m, datetime.datetime(2026, 11, 30, 12)), list)

    def test_the_phone_hears_about_claps_too(self):
        from glowstage.remote import Remote
        server = Remote.__new__(Remote)
        server.manager = self.m
        self.assertEqual(server._sound(), {"on": False, "last": "", "problem": "", "clap": False})
        self.clap.configure({"on": True})
        self.clap.last = time.time()
        got = server._sound()
        self.assertTrue(got["clap"])
        self.assertTrue(got["last"].startswith("Two claps, "))
        self.assertFalse(got["on"])

    def test_claps_just_after_midnight_are_newer_than_a_doorbell_before_it(self):
        from glowstage.remote import Remote
        server = Remote.__new__(Remote)
        server.manager = self.m
        self.clap.configure({"on": True})
        before = datetime.datetime(2026, 11, 30, 23, 58).timestamp()
        self.m.soundalerts.last = ("doorbell", before)                 # (23:58)
        self.clap.last = before + 7 * 60                                # (00:05, the next day)
        self.assertTrue(server._sound()["last"].startswith("Two claps, 00:05"))
        self.clap.last = before - 60                                    # (claps at 23:57: the doorbell is the newer one)
        self.assertTrue(server._sound()["last"].startswith("Doorbell"))


class Source(unittest.TestCase):
    """The window, Ctrl+K and the mock are read as text (the browser isn't started)."""

    @classmethod
    def setUpClass(cls):
        cls.setup = (UI / "setup.js").read_text(encoding="utf-8")
        cls.rows = cls.setup[cls.setup.index("function clapRows()"):cls.setup.index("/* On air with OBS Studio")]
        cls.commands = (UI / "commands.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.phone = (UI / "phone.html").read_text(encoding="utf-8")

    def test_the_switch_the_lights_choice_and_the_test_area(self):
        self.assertIn('"aria-label": "Clap twice to switch the lights"', self.rows)
        self.assertIn('autoLine("clap", "Clap twice"', self.rows)
        self.assertIn('callRaw("set_clap"', self.rows)
        for words in ("Room lights", "All lights", '"Group: " + g'):
            self.assertIn(words, self.rows)
        self.assertIn('text: "Test"', self.rows)
        self.assertIn("Heard: two claps", self.rows)
        self.assertIn("Last heard: two claps", self.rows)
        self.assertIn('"aria-live": "polite"', self.rows)
        self.assertIn("test: !c.testing", self.rows)

    def test_the_privacy_line_and_the_shared_microphone(self):
        self.assertIn("SOUND_NOTE", self.rows)
        self.assertIn("nothing is recorded, saved or sent", self.setup)
        self.assertIn("same as for sound alerts", self.rows)
        self.assertIn('callRaw("set_sound_alerts", { mic: v })', self.rows)           # (the one microphone choice)

    def test_it_is_listed_after_sound_alerts_and_redraws_when_something_is_heard(self):
        body = self.setup[self.setup.index("function automaticSection()"):self.setup.index("/* \"When you're idle: dim the lights\"")]
        self.assertLess(body.index("soundAlertRows()"), body.index("clapRows()"))
        self.assertLess(body.index("clapRows()"), body.index("netWatchRows()"))
        self.assertIn("d.soundAlerts, d.clap,", self.setup)

    def test_nothing_else_shows_until_it_is_switched_on(self):
        self.assertIn('if (!c.on) return autoLine("clap", "Clap twice", main, { does });', self.rows)

    def test_ctrl_k_finds_it(self):
        self.assertIn('name: "Clap twice to switch the lights", where: "Setup · Automatic", go: "clap"', self.commands)
        self.assertIn("clap", self.commands[self.commands.index('go: "clap"'):][:300])

    def test_the_mock_has_it_and_a_flag(self):
        self.assertIn("/[?&]clap/", self.mock)
        self.assertIn("set_clap:", self.mock)
        self.assertIn("clap: {", self.mock)

    def test_the_phone_says_it_when_only_clapping_is_on(self):
        self.assertIn("s.sound.clap", self.phone)

    def test_the_module_says_what_it_does_with_the_sound(self):
        text = (SRC / "clap.py").read_text(encoding="utf-8")
        self.assertIn("thrown away", text)
        self.assertIn("nothing is recorded, saved or sent", text)

    def test_the_detector_never_touches_a_microphone_itself(self):
        text = (SRC / "clap.py").read_text(encoding="utf-8")
        self.assertNotIn("soundcard", text)                              # (the sound arrives from sound_alerts.py's one capture)


if __name__ == "__main__":
    unittest.main()
