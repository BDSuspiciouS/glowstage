"""Sound alerts in light (sound_alerts.py). The model is a fake that says what a test tells it to, the
microphone is a fake that hands out blocks of noise, and the lights' pulse (attention.notify) is a
recorder; one test runs the real model on a sound made here."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np

from glowstage import genre, setup_check, sound_alerts
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.sound_alerts import (BY_KEY, GONE, KINDS, QUIET, Resampler, SoundAlerts, Tracker, class_ids, class_names,
                                    clean_settings, heard, kind_settings, leveled, stored)
from glowstage.tray import tray_lines

NAMES = class_names()
IDS = class_ids(NAMES)
MUSIC = NAMES.index("Music")


def at(name, value):
    """A window's scores: 0 everywhere but for the class named."""
    out = np.zeros(len(NAMES), dtype=np.float32)
    out[NAMES.index(name)] = value
    return out


class Classes(unittest.TestCase):
    def test_every_class_a_kind_listens_for_is_in_yamnets_list(self):
        self.assertEqual(len(NAMES), 521)
        for kind in KINDS:
            for name, threshold in kind.classes:
                with self.subTest(kind=kind.key, name=name):
                    self.assertIn(name, NAMES)
                    self.assertTrue(0.1 <= threshold <= 0.9)

    def test_the_ids_are_the_classes_row_in_the_csv(self):
        self.assertEqual({i for i, _ in IDS["doorbell"]}, {NAMES.index("Doorbell"), NAMES.index("Ding-dong")})
        self.assertEqual({i for i, _ in IDS["knock"]}, {NAMES.index("Knock")})
        self.assertEqual({i for i, _ in IDS["alarm"]}, {NAMES.index("Smoke detector, smoke alarm"), NAMES.index("Fire alarm")})
        self.assertEqual({i for i, _ in IDS["phone"]}, {NAMES.index("Telephone bell ringing"), NAMES.index("Ringtone")})
        self.assertEqual({i for i, _ in IDS["baby"]}, {NAMES.index("Baby cry, infant cry")})
        self.assertEqual({i for i, _ in IDS["dog"]}, {NAMES.index("Bark")})
        self.assertEqual({i for i, _ in IDS["beep"]}, {NAMES.index("Beep, bleep"), NAMES.index("Microwave oven")})

    def test_a_class_that_isnt_there_is_an_error(self):
        with self.assertRaises(KeyError):
            class_ids(["Speech", "Music"])

    def test_the_kinds_defaults(self):
        self.assertEqual({k.key: k.color for k in KINDS}, {
            "alarm": "#ff2a2a", "baby": "#ff8fc0", "phone": "#25d366", "doorbell": "#ffb000", "knock": "#ff8c00",
            "dog": "#2d9cff", "beep": "#ffffff"})
        self.assertEqual(BY_KEY["alarm"].rounds, 5)
        self.assertEqual(BY_KEY["doorbell"].rounds, 3)
        self.assertGreater(BY_KEY["alarm"].rounds, BY_KEY["doorbell"].rounds)
        self.assertTrue(all(1 <= k.rounds <= 5 for k in KINDS))
        self.assertEqual({k.key for k in KINDS if k.on}, {"alarm", "baby", "phone", "doorbell", "knock"})


class Thresholds(unittest.TestCase):
    def test_a_class_above_its_threshold_is_heard(self):
        self.assertEqual(heard(at("Doorbell", 0.31), IDS, MUSIC), {"doorbell"})
        self.assertEqual(heard(at("Ding-dong", 0.31), IDS, MUSIC), {"doorbell"})
        self.assertEqual(heard(at("Doorbell", 0.29), IDS, MUSIC), set())
        self.assertEqual(heard(at("Knock", 0.36), IDS, MUSIC), {"knock"})
        self.assertEqual(heard(at("Knock", 0.34), IDS, MUSIC), set())
        self.assertEqual(heard(at("Bark", 0.41), IDS, MUSIC), {"dog"})
        self.assertEqual(heard(at("Baby cry, infant cry", 0.41), IDS, MUSIC), {"baby"})
        self.assertEqual(heard(at("Ringtone", 0.41), IDS, MUSIC), {"phone"})
        self.assertEqual(heard(at("Fire alarm", 0.36), IDS, MUSIC), {"alarm"})
        self.assertEqual(heard(at("Microwave oven", 0.41), IDS, MUSIC), {"beep"})

    def test_the_other_classes_of_the_same_family_dont_count(self):
        # "Alarm", "Buzzer", "Ding", "Telephone" and "Alarm clock" are too broad: a kettle, a car, a game
        for name in ("Alarm", "Buzzer", "Ding", "Telephone", "Alarm clock", "Car alarm", "Speech", "Music"):
            self.assertEqual(heard(at(name, 0.99), IDS, MUSIC), set(), name)

    def test_music_raises_the_threshold_but_not_for_an_alarm(self):
        s = at("Doorbell", 0.4)
        s[MUSIC] = 0.7
        self.assertEqual(heard(s, IDS, MUSIC), set())
        s[MUSIC] = 0.5
        self.assertEqual(heard(s, IDS, MUSIC), {"doorbell"})
        s = at("Smoke detector, smoke alarm", 0.4)
        s[MUSIC] = 0.9
        self.assertEqual(heard(s, IDS, MUSIC), {"alarm"})

    def test_a_beep_gives_way_to_an_alarm_or_a_phone(self):
        s = at("Beep, bleep", 0.6)
        s[NAMES.index("Smoke detector, smoke alarm")] = 0.5
        self.assertEqual(heard(s, IDS, MUSIC), {"alarm"})
        s = at("Beep, bleep", 0.6)
        s[NAMES.index("Ringtone")] = 0.5
        self.assertEqual(heard(s, IDS, MUSIC), {"phone"})
        self.assertEqual(heard(at("Beep, bleep", 0.6), IDS, MUSIC), {"beep"})


class Firing(unittest.TestCase):
    ALL = {k.key for k in KINDS}

    def feed(self, tracker, seq, start=100.0, step=0.5, enabled=None):
        """seq: for each window the kinds heard (a set, or a string for one). Returns [(time, kind)] fired."""
        out, t = [], start
        for hits in seq:
            hits = {hits} if isinstance(hits, str) else set(hits)
            out += [(t, k) for k in tracker.update(hits, self.ALL if enabled is None else enabled, t)]
            t += step
        return out

    def test_it_fires_after_the_windows_in_a_row_a_kind_needs(self):
        self.assertEqual(BY_KEY["doorbell"].windows, 2)
        self.assertEqual(self.feed(Tracker(), ["doorbell"]), [])
        self.assertEqual(self.feed(Tracker(), ["doorbell", "doorbell"]), [(100.5, "doorbell")])
        self.assertEqual(BY_KEY["baby"].windows, 3)
        self.assertEqual(self.feed(Tracker(), ["baby", "baby"]), [])
        self.assertEqual(self.feed(Tracker(), ["baby", "baby", "baby"]), [(101.0, "baby")])

    def test_windows_with_a_gap_of_more_than_one_dont_add_up(self):
        self.assertEqual(self.feed(Tracker(), ["doorbell", set(), set(), "doorbell", set(), set(), "doorbell"]), [])

    def test_one_window_that_misses_it_between_two_that_hear_it_is_allowed(self):
        # (a smoke detector's beeps, a baby's breath: they fall between two windows now and then)
        self.assertEqual(self.feed(Tracker(), ["alarm", set(), "alarm"]), [(101.0, "alarm")])
        self.assertEqual(self.feed(Tracker(), ["baby", set(), "baby", "baby"]), [(101.5, "baby")])
        self.assertEqual(self.feed(Tracker(), ["baby", set(), "baby", set(), set(), "baby"]), [])

    def test_one_alert_for_a_sound_that_goes_on(self):
        long_ring = ["alarm"] * 200                  # 100 seconds of alarm
        self.assertEqual(self.feed(Tracker(), long_ring), [(100.5, "alarm")])

    def test_a_sound_with_gaps_shorter_than_two_seconds_is_still_one_event(self):
        beeps = (["alarm"] * 3 + [set()] * (GONE - 1)) * 40
        self.assertEqual(len(self.feed(Tracker(), beeps)), 1)

    def test_a_new_event_after_the_quiet_time_fires_again(self):
        quiet_windows = int(QUIET / 0.5) + GONE
        fired = self.feed(Tracker(), ["doorbell"] * 3 + [set()] * quiet_windows + ["doorbell"] * 3)
        self.assertEqual([k for _, k in fired], ["doorbell", "doorbell"])
        self.assertGreaterEqual(fired[1][0] - fired[0][0], QUIET)

    def test_a_new_event_within_the_quiet_time_is_let_go_by_and_not_fired_late(self):
        fired = self.feed(Tracker(), ["doorbell"] * 2 + [set()] * GONE + ["doorbell"] * 200)
        self.assertEqual(len(fired), 1)           # (the second event began 4 s later and went on: still that event)

    def test_every_kind_has_its_own_quiet_time(self):
        fired = self.feed(Tracker(), [{"doorbell"}, {"doorbell", "knock"}, {"knock"}, set()])
        self.assertEqual({k for _, k in fired}, {"doorbell", "knock"})

    def test_only_the_kinds_that_are_switched_on_fire(self):
        seq = [{"doorbell", "dog", "alarm"}] * 4
        self.assertEqual({k for _, k in self.feed(Tracker(), seq, enabled={"doorbell"})}, {"doorbell"})
        self.assertEqual(self.feed(Tracker(), seq, enabled=set()), [])

    def test_switching_a_kind_off_forgets_its_count(self):
        t = Tracker()
        self.feed(t, ["doorbell"], enabled={"doorbell"})
        self.feed(t, ["doorbell"], start=101, enabled=set())
        self.assertEqual(self.feed(t, ["doorbell"], start=102, enabled={"doorbell"}), [])

    def test_reset_starts_over(self):
        t = Tracker()
        self.assertEqual(len(self.feed(t, ["knock"] * 2)), 1)
        t.reset()
        self.assertEqual(len(self.feed(t, ["knock"] * 2, start=101)), 1)       # (no quiet time left from before)


class Sound(unittest.TestCase):
    def test_silence_is_not_scored_and_quiet_rooms_are_lifted(self):
        self.assertIsNone(leveled(np.zeros(15600, dtype=np.float32)))
        self.assertIsNone(leveled(np.full(15600, 1e-5, dtype=np.float32)))
        wave = np.sin(np.arange(15600) / 5).astype(np.float32) * 0.01
        lifted = leveled(wave)
        self.assertGreater(float(np.abs(lifted).max()), float(np.abs(wave).max()) * 4)
        self.assertLessEqual(float(np.abs(lifted).max()), 1.0)
        for scale in (1, 10, 60):       # (every window ends up at the same level: 0.1 RMS, or 8 times what it was)
            rms = float(np.sqrt(np.mean(leveled(wave * scale) ** 2)))
            self.assertAlmostEqual(rms, min(sound_alerts.TARGET, float(np.sqrt(np.mean((wave * scale) ** 2))) * sound_alerts.MAX_GAIN), delta=0.002)

    def test_blocks_resample_the_same_as_the_whole(self):
        rng = np.random.default_rng(3)
        wave = (rng.normal(0, 0.1, sound_alerts.CHUNK * 3)).astype(np.float32)
        r = Resampler()
        parts = [r.push(wave[i * sound_alerts.CHUNK:(i + 1) * sound_alerts.CHUNK]) for i in range(3)]
        for p in parts:
            self.assertEqual(len(p), sound_alerts.HOP)
        # (the first block starts from silence: the same as the whole sound with a short silence in front)
        got, whole = np.concatenate(parts), genre.to_16k(np.concatenate([np.zeros(94, dtype=np.float32), wave]))
        self.assertEqual(len(got), len(whole))
        np.testing.assert_allclose(got, whole, atol=1e-5)


class Settings(unittest.TestCase):
    def test_what_is_missing_or_damaged_is_the_default(self):
        for raw in (None, {}, "x", 5, {"kinds": "x"}, {"kinds": {"doorbell": 3}}):
            got = stored(raw)
            self.assertFalse(got["on"])
            self.assertEqual(got["mic"], "default")
            self.assertEqual(got["lights"], "")
            self.assertEqual({k: v["color"] for k, v in got["kinds"].items()}, {k.key: k.color for k in KINDS})
            self.assertEqual({k for k, v in got["kinds"].items() if v["on"]}, {"alarm", "baby", "phone", "doorbell", "knock"})
        self.assertEqual(kind_settings({"dog": {"on": True, "color": "red"}})["dog"], {"on": True, "color": "#2d9cff"})
        self.assertEqual(kind_settings({"doorbell": {"on": False, "color": "#00FF00"}})["doorbell"], {"on": False, "color": "#00ff00"})

    def test_cleaning_a_change(self):
        ids = {"a": 1, "b": 2}
        cur = {"on": False, "mic": "default", "lights": "", "kinds": {}}
        got = clean_settings({"on": True, "mic": "usb-1", "lights": "light:b",
                              "kinds": {"dog": {"on": True}, "doorbell": {"color": " #00FF64 "}}}, cur, ["Desk"], ids)
        self.assertTrue(got["on"])
        self.assertEqual((got["mic"], got["lights"]), ("usb-1", "light:b"))
        self.assertTrue(got["kinds"]["dog"]["on"])
        self.assertEqual(got["kinds"]["doorbell"]["color"], "#00ff64")
        self.assertTrue(got["kinds"]["alarm"]["on"])
        self.assertEqual(clean_settings({"lights": "group:desk"}, got, ["Desk"], ids)["lights"], "group:Desk")
        self.assertEqual(clean_settings({"lights": ""}, got, ["Desk"], ids)["lights"], "")
        self.assertEqual(clean_settings({"mic": ""}, got, ["Desk"], ids)["mic"], "default")
        self.assertEqual(clean_settings({"kinds": {"dog": {"color": ""}}}, got, [], ids)["kinds"]["dog"]["color"], "#2d9cff")

    def test_refused_changes(self):
        ids = {"a": 1}
        for bad in ({"kinds": {"toaster": {"on": True}}}, {"kinds": {"dog": {"color": "blue"}}}, {"lights": "light:z"},
                    {"lights": "group:Bed"}, {"kinds": {"dog": True}}, "on", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    clean_settings(bad, {}, ["Desk"], ids)

    def test_the_default_in_the_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp) / "config.json")
            self.assertEqual(cfg["settings"]["sound_alerts"], {"on": False, "mic": "default", "lights": "", "kinds": {}})


class Listener(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.calls = []
        self.m.attention = NS(notify=lambda color, ids=None, rounds=1: self.calls.append((color, ids, rounds)) or 2)
        self.scores = np.zeros(len(NAMES), dtype=np.float32)
        self.scored = 0
        self.alerts = SoundAlerts(self.m, scorer=self.scorer, opener=lambda source: None)
        self.settings(on=True)

    def tearDown(self):
        self.alerts.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def scorer(self, wave):
        self.scored += 1
        return self.scores

    def settings(self, **kw):
        cur = self.m.config["settings"]["sound_alerts"]
        self.m.config["settings"]["sound_alerts"] = {**cur, **kw}

    def kinds(self, **kw):
        self.settings(kinds={k: v if isinstance(v, dict) else {"on": v} for k, v in kw.items()})

    def window(self, now, loud=True):
        wave = np.full(sound_alerts.WINDOW, 0.05 if loud else 0.0, dtype=np.float32)
        return self.alerts.window(wave, self.scorer, IDS, MUSIC, now)

    def test_a_fired_alert_pulses_the_lights_in_the_kinds_color_and_rounds(self):
        self.scores = at("Smoke detector, smoke alarm", 0.6)
        self.assertEqual(self.window(1.0), [])
        self.assertEqual(self.window(1.5), ["alarm"])
        self.assertEqual(self.calls, [("#ff2a2a", None, 5)])
        self.scores = at("Doorbell", 0.6)
        self.window(10.0)
        self.assertEqual(self.window(10.5), ["doorbell"])
        self.assertEqual(self.calls[-1], ("#ffb000", None, 3))

    def test_with_colour_blind_friendly_signals_the_phone_is_a_bluish_green_and_the_rest_is_as_it_was(self):
        self.m.config["settings"]["colorblind_signals"] = True
        self.scores = at("Telephone bell ringing", 0.6)
        self.window(1.0)
        self.window(1.5)
        self.assertEqual(self.window(2.0), ["phone"])
        self.assertEqual(self.calls[-1], ("#00be8c", None, 3))
        self.assertEqual(self.alerts.describe()["kinds"][2]["color"], "#00be8c")         # (the window shows what the lights show)
        self.scores = at("Smoke detector, smoke alarm", 0.6)
        self.window(10.0)
        self.assertEqual(self.window(10.5), ["alarm"])
        self.assertEqual(self.calls[-1], ("#ff2a2a", None, 5))
        self.m.config["settings"]["colorblind_signals"] = False                          # (and back, without a restart)
        self.assertEqual(self.alerts.shown_color("phone"), "#25d366")

    def test_a_phone_color_you_picked_is_kept_with_colour_blind_friendly_signals(self):
        self.m.config["settings"]["colorblind_signals"] = True
        self.kinds(phone={"on": True, "color": "#ff00aa"})
        self.assertEqual(self.alerts.shown_color("phone"), "#ff00aa")

    def test_your_color_and_your_lights_are_used(self):
        self.m.groups_info = lambda: []
        self.m.my_groups = lambda: [{"name": "Desk"}]
        self.m.group_lights = lambda name: ["a", "b"] if name == "Desk" else []
        self.settings(lights="group:Desk")
        self.kinds(doorbell={"on": True, "color": "#00ff64"})
        self.scores = at("Ding-dong", 0.5)
        self.window(1.0)
        self.window(1.5)
        self.assertEqual(self.calls, [("#00ff64", ["a", "b"], 3)])

    def test_one_light(self):
        self.m.devices["lamp"] = object()
        self.settings(lights="light:lamp")
        self.assertEqual(self.alerts.lights(), ["lamp"])
        self.settings(lights="light:gone")          # (a light that isn't there any more: every light)
        self.assertIsNone(self.alerts.lights())
        self.settings(lights="")
        self.assertIsNone(self.alerts.lights())

    def test_only_the_kinds_switched_on_fire(self):
        self.kinds(doorbell=False, dog=True)
        self.scores = at("Doorbell", 0.9)
        self.window(1.0)
        self.window(1.5)
        self.assertEqual(self.calls, [])
        self.scores = at("Bark", 0.9)
        self.window(2.0)
        self.assertEqual(self.window(2.5), ["dog"])
        self.assertEqual(self.calls, [("#2d9cff", None, 2)])

    def test_one_alert_and_a_quiet_time(self):
        self.scores = at("Knock", 0.9)
        for i in range(10):
            self.window(1.0 + i * 0.5)
        self.assertEqual(len(self.calls), 1)
        self.scores = np.zeros(len(NAMES), dtype=np.float32)
        for i in range(GONE):
            self.window(6.0 + i * 0.5)
        self.scores = at("Knock", 0.9)
        self.window(8.0)
        self.assertEqual(self.window(8.5), [])            # (a second event 7 s after the first: within the quiet time, let go by)
        self.assertEqual(len(self.calls), 1)
        for i in range(60):                               # ... and not shown late either, while it goes on
            self.window(9.0 + i * 0.5)
        self.assertEqual(len(self.calls), 1)

    def test_silence_is_not_scored(self):
        self.window(1.0, loud=False)
        self.assertEqual(self.scored, 0)
        self.window(1.5)
        self.assertEqual(self.scored, 1)

    def test_nothing_is_scored_with_nothing_switched_on(self):
        self.kinds(**{k.key: False for k in KINDS})
        self.window(1.0)
        self.assertEqual(self.scored, 0)

    def test_a_light_show_or_dark_lights_dont_stop_it_being_remembered(self):
        def refuse(color, ids=None, rounds=1):
            raise ValueError("The light show has the lights now")
        self.m.attention = NS(notify=refuse)
        self.scores = at("Doorbell", 0.9)
        self.window(1.0)
        self.assertEqual(self.window(1.5), ["doorbell"])
        self.assertEqual(self.alerts.describe()["last"]["label"], "Doorbell")
        self.assertRegex(self.alerts.describe()["last"]["at"], r"^\d\d:\d\d$")

    def test_the_test_button_shows_the_kinds_pulse_even_when_off(self):
        self.settings(on=False)
        self.kinds(baby={"on": False, "color": "#112233"})
        self.assertEqual(self.alerts.test("baby"), 2)
        self.assertEqual(self.calls, [("#112233", None, 3)])
        self.assertEqual(self.alerts.test("alarm"), 2)
        self.assertEqual(self.calls[-1], ("#ff2a2a", None, 5))
        self.assertIsNone(self.alerts.describe()["last"])           # (a test isn't something heard)
        with self.assertRaises(ValueError):
            self.alerts.test("toaster")

    def test_configure_saves_and_applies(self):
        self.settings(on=False)
        self.alerts.configure({"kinds": {"dog": {"on": True, "color": "#123456"}}, "mic": "m1"})
        s = self.m.config["settings"]["sound_alerts"]
        self.assertFalse(s["on"])
        self.assertEqual((s["mic"], s["kinds"]["dog"]), ("m1", {"on": True, "color": "#123456"}))
        self.assertFalse(self.alerts.running())
        with self.assertRaises(ValueError):
            self.alerts.configure({"kinds": {"toaster": {"on": True}}})

    def test_what_the_window_and_the_report_say(self):
        d = self.alerts.describe()
        self.assertTrue(d["on"])
        self.assertEqual([k["key"] for k in d["kinds"]], [k.key for k in KINDS])
        self.assertEqual(d["kinds"][0], {"key": "alarm", "label": "Smoke or fire alarm", "on": True, "color": "#ff2a2a", "rounds": 5})
        self.assertIn("on (5 kinds", self.alerts.summary())
        self.settings(on=False)
        self.assertEqual(self.alerts.summary(), "off")
        self.assertEqual(self.alerts.tip(), "")

    def test_the_tray_tooltip_and_the_check_mention_it_only_when_on(self):
        m = NS(automations=NS(active=None, paused_until=lambda: 0), focus=NS(active=False), sleep=NS(active=False),
               night=NS(applied=None), openrgb=NS(status="connected"), devices={}, visible_ids=lambda: [], soundalerts=self.alerts)
        self.assertIn("Sound alerts on", tray_lines(m))
        self.settings(on=False)
        self.assertFalse([ln for ln in tray_lines(m) if "Sound alerts" in ln])
        app = NS(manager=NS(soundalerts=self.alerts))
        self.assertIsNone(setup_check.check_sound_alerts(app, setup_check.Probes()))
        self.settings(on=True)
        got = setup_check.check_sound_alerts(app, setup_check.Probes())
        self.assertEqual(got.level, setup_check.OK)
        self.alerts.missing = True
        self.assertEqual(setup_check.check_sound_alerts(app, setup_check.Probes()).level, setup_check.BAD)
        self.alerts.missing = False
        self.kinds(**{k.key: False for k in KINDS})
        self.assertEqual(setup_check.check_sound_alerts(app, setup_check.Probes()).level, setup_check.WARN)
        self.assertIsNone(setup_check.check_sound_alerts(NS(manager=NS()), setup_check.Probes()))


class FakeInput:
    """A microphone that hands out noise as fast as it is asked, and counts how much."""
    name, id = "Fake microphone", "fake"

    def __init__(self):
        self.frames, self.opened, self.closed = 0, 0, 0

    def open(self):
        return self

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1

    def record(self, frames):
        self.frames += frames
        time.sleep(0.002)
        return np.full(frames, 0.05, dtype=np.float32)

    def still_right(self):
        return True


class Thread(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.calls = []
        self.m.attention = NS(notify=lambda color, ids=None, rounds=1: self.calls.append((color, ids, rounds)) or 1)
        self.mic, self.opened, self.loaded = FakeInput(), [], []
        self.hear = at("Doorbell", 0.0)

        def load():
            self.loaded.append(1)
            return lambda wave: self.hear

        def open_(source):
            self.opened.append(source)
            return self.mic

        self.alerts = SoundAlerts(self.m, scorer=load, opener=open_)

    def tearDown(self):
        self.m.config["settings"]["sound_alerts"]["on"] = False
        self.alerts.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def wait(self, test, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if test():
                return True
            time.sleep(0.01)
        return test()

    def test_off_means_no_thread_no_microphone_no_model(self):
        self.alerts.start()
        self.alerts.changed()
        time.sleep(0.1)
        self.assertFalse(self.alerts.running())
        self.assertEqual((self.opened, self.loaded), ([], []))
        self.assertNotIn("sound-alerts", [t.name for t in threading.enumerate()])

    def test_on_listens_to_the_chosen_microphone_and_off_lets_everything_go(self):
        self.alerts.configure({"on": True, "mic": "fake"})
        self.assertTrue(self.wait(lambda: self.alerts.listening))
        self.assertTrue(self.alerts.running())
        self.assertEqual((self.opened, self.loaded), (["fake"], [1]))
        self.assertTrue(self.alerts.describe()["listening"])
        self.assertEqual(self.alerts.describe()["device"], "Fake microphone")
        self.assertTrue(self.wait(lambda: self.mic.frames > 48000))
        self.alerts.configure({"on": False})
        self.assertTrue(self.wait(lambda: not self.alerts.running()))
        self.assertEqual((self.mic.opened, self.mic.closed), (1, 1))
        self.assertFalse(self.alerts.listening)
        frames = self.mic.frames
        time.sleep(0.1)
        self.assertEqual(self.mic.frames, frames)               # (nothing is read any more)

    def test_a_sound_heard_end_to_end_pulses_the_lights_once(self):
        self.alerts.configure({"on": True, "mic": "fake"})
        self.assertTrue(self.wait(lambda: self.alerts.listening))
        self.hear = at("Fire alarm", 0.7)
        self.assertTrue(self.wait(lambda: self.calls))
        time.sleep(0.2)
        self.assertEqual(self.calls, [("#ff2a2a", None, 5)])
        self.assertEqual(self.alerts.describe()["last"]["kind"], "alarm")

    def test_a_microphone_that_isnt_there_is_waited_for_and_never_swapped(self):
        self.mic = None
        self.alerts._opener = lambda source: self.opened.append(source)
        self.alerts.configure({"on": True, "mic": "gone"})
        self.assertTrue(self.wait(lambda: self.alerts.missing))
        self.assertFalse(self.alerts.listening)
        self.assertEqual(set(self.opened), {"gone"})
        self.assertIn("isn't there", setup_check.check_sound_alerts(NS(manager=NS(soundalerts=self.alerts)), setup_check.Probes()).text)

    def test_a_missing_model_is_said_and_nothing_listens(self):
        def load():
            raise FileNotFoundError("nope")
        self.alerts._load = load
        self.alerts.configure({"on": True})
        self.assertTrue(self.wait(lambda: self.alerts.error))
        self.assertEqual(self.alerts.error, "AI model not found")
        self.assertTrue(self.wait(lambda: not self.alerts.running()))
        self.assertEqual(self.opened, [])


@unittest.skipUnless(genre.MODEL.is_file() and genre.CLASS_MAP.is_file(), "the YAMNet model isn't here")
class RealModel(unittest.TestCase):
    def test_a_smoke_alarm_sound_is_heard_as_an_alarm_and_silence_and_noise_are_not(self):
        scorer = sound_alerts.load_scorer()
        t = np.arange(sound_alerts.WINDOW) / genre.SR
        beeps = np.sin(2 * np.pi * 3100 * t) * ((t % 0.3) < 0.2)                 # short 3.1 kHz beeps, like a smoke detector's
        got = heard(scorer(leveled((beeps * 0.3).astype(np.float32))), IDS, MUSIC)
        self.assertIn("alarm", got)
        self.assertNotIn("beep", got)                                           # (it gives way to the alarm)
        noise = np.random.default_rng(1).normal(0, 0.1, sound_alerts.WINDOW).astype(np.float32)
        self.assertEqual(heard(scorer(leveled(noise)), IDS, MUSIC), set())
        self.assertIsNone(leveled(np.zeros(sound_alerts.WINDOW, dtype=np.float32)))


if __name__ == "__main__":
    unittest.main()
