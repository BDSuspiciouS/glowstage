"""Help for a light that keeps dropping off: the count per light (once per real drop, 24 hours, not while the PC
sleeps or when everything goes at once, safe for many threads), the Check my setup row and its tips per kind,
the data Home gets, a removed light forgotten, and the Home note in the window's source.
No real light, OpenRGB, Razer, SteelSeries or network search is touched: the manager is only built, never started."""

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import drops, setup_check
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.devices.registry import drivers
from glowstage.drops import BURST_SECONDS, KEEP, RESUME_GRACE, TROUBLE, WINDOW, DropLog
from glowstage.manager import DeviceManager
from glowstage.setup_check import WARN, Probes

UI = Path(__file__).parent.parent / "glowstage" / "ui"
APP_JS = (UI / "app.js").read_text(encoding="utf-8")
MOCK_JS = (UI / "mock.js").read_text(encoding="utf-8")
START = 1_800_000_000.0        # a fixed moment (the clock is a fake: nothing here waits)


class Clock:
    def __init__(self, now=START):
        self.now = now
        self._lock = threading.Lock()

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Light(Device):
    def __init__(self, dev_id, kind="wled", online=True, name=None):
        super().__init__(dev_id, name or dev_id)
        self.kind = kind
        self.online = online
        self.connected = 0

    def connect(self):
        self.connected += 1
        raise OSError("timed out")

    def apply(self, state):
        pass


def three_drops(log, clock, dev_id="a", gap=60):
    for _ in range(TROUBLE):
        log.record(dev_id)
        clock.advance(gap)


class Counting(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.log = DropLog(self.clock)

    def test_every_drop_counts_once(self):
        for n in range(1, 5):
            self.assertTrue(self.log.record("a"))
            self.clock.advance(60)
            self.assertEqual(self.log.count("a"), n)

    def test_other_lights_have_their_own_count(self):
        three_drops(self.log, self.clock, "a")
        self.assertEqual((self.log.count("a"), self.log.count("b")), (3, 0))

    def test_nothing_to_say_below_three(self):
        self.log.record("a")
        self.clock.advance(60)
        self.log.record("a")
        self.assertIsNone(self.log.trouble("a"))
        self.clock.advance(60)
        self.log.record("a")
        t = self.log.trouble("a")
        self.assertEqual(t["count"], 3)
        self.assertEqual(t["last"], self.clock.now)

    def test_the_window_is_24_hours(self):
        three_drops(self.log, self.clock, "a", gap=3600)         # at 0, 1 and 2 hours
        self.assertEqual(self.log.count("a"), 3)
        self.clock.now = START + WINDOW - 1                       # the first one is almost a day old
        self.assertEqual(self.log.count("a"), 3)
        self.clock.now = START + WINDOW                           # a day: it ages out, and 2 is not trouble
        self.assertEqual(self.log.count("a"), 2)
        self.assertIsNone(self.log.trouble("a"))

    def test_until_says_when_the_note_goes(self):
        three_drops(self.log, self.clock, "a", gap=3600)
        self.clock.advance(10)
        t = self.log.trouble("a")
        self.assertEqual(t["until"], START + WINDOW)              # (when the oldest has aged out, 2 are left)
        self.clock.now = t["until"]
        self.assertIsNone(self.log.trouble("a"))

    def test_more_drops_move_until_on(self):
        for _ in range(5):
            self.log.record("a")
            self.clock.advance(100)
        self.assertEqual(self.log.trouble("a")["until"], START + 200 + WINDOW)   # (the 3rd of 5 has to age out too)

    def test_today_is_since_midnight(self):
        self.clock.now = time.mktime((2026, 11, 29, 12, 0, 0, 0, 0, -1))
        three_drops(self.log, self.clock, "a")
        self.clock.now = time.mktime((2026, 11, 30, 9, 0, 0, 0, 0, -1))      # (the next morning: those three are from yesterday)
        self.assertFalse(self.log.trouble("a")["today"])
        for _ in range(3):
            self.log.record("a")
            self.clock.advance(60)
        self.assertEqual(self.log.count("a"), 6)
        self.assertFalse(self.log.trouble("a")["today"])
        self.clock.now = time.mktime((2026, 11, 30, 23, 0, 0, 0, 0, -1))     # (and in the evening only the morning's are left)
        self.assertEqual(self.log.count("a"), 3)
        self.assertTrue(self.log.trouble("a")["today"])

    def test_one_that_drops_all_the_time_stays_small(self):
        for _ in range(KEEP + 100):
            self.log.record("a")
            self.clock.advance(10)
        self.assertLessEqual(self.log.count("a"), KEEP)

    def test_a_removed_light_forgets_its_count(self):
        three_drops(self.log, self.clock, "a")
        three_drops(self.log, self.clock, "b")
        self.log.forget("a")
        self.assertEqual((self.log.count("a"), self.log.count("b")), (0, 3))
        self.assertIsNone(self.log.trouble("a"))


class WhatIsNotItsFault(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.log = DropLog(self.clock)

    def test_not_while_the_pc_sleeps(self):
        self.log.sleeping(True)
        self.assertFalse(self.log.record("a"))
        self.clock.advance(3600)
        self.assertFalse(self.log.record("a"))
        self.assertEqual(self.log.count("a"), 0)

    def test_not_for_a_minute_after_it_wakes(self):
        self.log.sleeping(True)
        self.clock.advance(3600)
        self.log.sleeping(False)
        self.clock.advance(RESUME_GRACE - 1)
        self.assertFalse(self.log.record("a"))
        self.clock.advance(2)
        self.assertTrue(self.log.record("a"))                     # (then it counts again: a real drop later is a drop)
        self.assertEqual(self.log.count("a"), 1)

    def test_thirteen_lights_at_sleep_are_none(self):
        self.log.sleeping(True)
        for n in range(13):
            self.log.record(f"light{n}")
        self.log.sleeping(False)
        for n in range(13):
            self.log.record(f"light{n}")                          # (and again as they come back one by one)
        self.assertEqual(sum(self.log.count(f"light{n}") for n in range(13)), 0)

    def test_a_gap_in_the_monitor_means_the_pc_slept(self):
        self.log.look()
        self.clock.advance(15)
        self.log.look()
        self.assertTrue(self.log.record("a"))                     # (a normal 15 seconds changes nothing)
        self.clock.advance(3 * 3600)                              # asleep without Windows telling the app
        self.log.look()
        self.assertFalse(self.log.record("a"))
        self.clock.advance(RESUME_GRACE + 1)
        self.assertTrue(self.log.record("a"))

    def test_everything_at_once_is_one_event_not_one_each(self):
        for n in range(13):
            self.log.record(f"light{n}")
            self.clock.advance(0.2)
        self.assertEqual(sum(self.log.count(f"light{n}") for n in range(13)), 0)

    def test_the_ones_counted_just_before_the_third_are_taken_back(self):
        self.assertTrue(self.log.record("a"))
        self.clock.advance(1)
        self.assertTrue(self.log.record("b"))
        self.clock.advance(1)
        self.assertFalse(self.log.record("c"))                    # (three lights within 5 seconds: the network, not a light)
        self.assertEqual([self.log.count(i) for i in "abc"], [0, 0, 0])

    def test_two_lights_at_once_still_count(self):
        self.log.record("a")
        self.log.record("b")
        self.assertEqual((self.log.count("a"), self.log.count("b")), (1, 1))

    def test_the_event_goes_on_for_a_few_seconds_then_a_real_drop_counts(self):
        for i in "abc":
            self.log.record(i)
        self.clock.advance(BURST_SECONDS - 1)
        self.assertFalse(self.log.record("d"))                    # (the same event, a late one)
        self.clock.advance(BURST_SECONDS + 1)
        self.assertTrue(self.log.record("d"))

    def test_one_light_dropping_again_and_again_is_still_that_light(self):
        for _ in range(4):
            self.assertTrue(self.log.record("a"))
            self.clock.advance(1)
        self.assertEqual(self.log.count("a"), 4)


class Threads(unittest.TestCase):
    def test_many_threads_dropping_at_once(self):
        ticks = iter(range(10 ** 6))
        lock = threading.Lock()

        def clock():                    # (every look at the clock is 10 s later, so no event of "many at once")
            with lock:
                return START + next(ticks) * 10.0

        log = DropLog(clock)
        errors = []

        def work(i):
            try:
                for _ in range(40):
                    log.record(f"light{i}")
                    log.times(f"light{i}")
                    log.trouble(f"light{i}")
                    if i == 0:
                        log.forget("nobody")
            except Exception as e:           # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual([log.count(f"light{i}") for i in range(8)], [40] * 8)

    def test_a_forget_while_others_count(self):
        log = DropLog(Clock())
        stop = threading.Event()

        def count():
            n = 0
            while not stop.is_set() and n < 2000:
                log.record("a")
                n += 1

        t = threading.Thread(target=count)
        t.start()
        for _ in range(200):
            log.forget("a")
        stop.set()
        t.join(10)
        self.assertFalse(t.is_alive())


class WithTheManager(unittest.TestCase):
    """Lights marked offline the way the app does it (the setting of Device.online, a failed frame)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)               # (built, never started: no OpenRGB, Razer, SteelSeries or search)
        self.clock = Clock()
        self.m.drops = DropLog(self.clock)
        self.strip = Light("wled:1", name="Desk strip")
        self.m._register(self.strip)

    def tearDown(self):
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def drop_and_return(self, dev=None, times=1):
        dev = dev or self.strip
        for _ in range(times):
            dev.online = False
            self.clock.advance(30)
            dev.online = True
            self.clock.advance(30)

    def test_a_drop_is_counted_when_it_goes_from_answering_to_not(self):
        self.strip.online = False
        self.assertEqual(self.m.drops.count("wled:1"), 1)

    def test_marking_it_offline_again_is_not_another_drop(self):
        self.strip.online = False
        for _ in range(5):
            self.strip.online = False
        self.assertEqual(self.m.drops.count("wled:1"), 1)

    def test_coming_back_is_not_a_drop(self):
        self.strip.online = False
        self.strip.online = True
        self.strip.online = True
        self.assertEqual(self.m.drops.count("wled:1"), 1)

    def test_a_light_that_never_answered_has_no_drops(self):
        gone = Light("wled:2", online=False)
        self.m._register(gone)
        for _ in range(3):
            gone.online = False
        self.assertEqual(self.m.drops.count("wled:2"), 0)

    def test_retries_of_a_light_that_stays_gone_are_one_drop(self):
        self.strip.online = False
        for _ in range(6):                       # (the monitor tries again every 15 seconds)
            self.m._connect(self.strip)
        self.assertEqual(self.strip.connected, 6)
        self.assertEqual(self.m.drops.count("wled:1"), 1)

    def test_a_failed_frame_while_already_gone_is_not_another(self):
        self.m.report_error(self.strip, OSError("network down"))      # (a send that fails: the light goes offline)
        self.m.report_error(self.strip, OSError("network down"))
        self.m.report_error(self.strip, OSError("network down"))
        self.assertEqual(self.m.drops.count("wled:1"), 1)
        self.assertFalse(self.strip.online)

    def test_an_error_that_is_not_the_network_is_not_a_drop(self):
        self.m.report_error(self.strip, ValueError("odd answer"))
        self.assertEqual(self.m.drops.count("wled:1"), 0)

    def test_the_home_data_comes_from_three_drops(self):
        self.drop_and_return(times=2)
        self.assertNotIn("drops", self.m.snapshot()["devices"][0])
        self.drop_and_return()
        d = self.m.snapshot()["devices"][0]
        self.assertEqual(d["drops"]["count"], 3)
        self.assertEqual(set(d["drops"]), {"count", "last", "today", "until"})
        self.assertIn(d["drops"]["last"], (self.clock.now - 60, self.clock.now - 30))
        json.dumps(d)                                   # (it goes to the window as it is)

    def test_the_data_goes_when_the_count_falls_below_three(self):
        self.drop_and_return(times=3)
        self.clock.advance(WINDOW)
        self.assertNotIn("drops", self.m.snapshot()["devices"][0])

    def test_a_pc_that_sleeps_does_not_count_for_every_light(self):
        lights = [Light(f"wled:{n}") for n in range(2, 15)]
        for d in lights:
            self.m._register(d)
        self.m.config["settings"]["away_lights"] = ""
        self.m.away.set("asleep", True)                  # (what Windows tells the app: away.py)
        for d in [self.strip, *lights]:
            d.online = False
        self.m.away.set("asleep", False)
        self.clock.advance(5)
        for d in [self.strip, *lights]:
            d.online = True
        self.clock.advance(RESUME_GRACE + 1)
        self.assertEqual(sum(self.m.drops.count(d.id) for d in [self.strip, *lights]), 0)
        self.strip.online = False                        # (a real drop later counts)
        self.assertEqual(self.m.drops.count("wled:1"), 1)

    def test_a_removed_light_forgets_its_count(self):
        self.drop_and_return(times=3)
        self.assertEqual(self.m.drops.count("wled:1"), 3)
        self.m.forget("wled:1")                          # (a network light is removed from Glowstage)
        self.assertEqual(self.m.drops.count("wled:1"), 0)
        self.strip.online = False                        # (the old object going offline later isn't counted for anything)
        self.assertEqual(self.m.drops.count("wled:1"), 0)

    def test_a_light_that_comes_back_new_keeps_counting(self):
        self.drop_and_return()
        again = Light("wled:1", name="Desk strip")       # (SteelSeries and Razer lights come back as a new object)
        self.m._register(again)
        self.drop_and_return(again)
        self.assertEqual(self.m.drops.count("wled:1"), 2)

    def test_the_old_object_of_a_replaced_light_does_not_count(self):
        again = Light("wled:1")
        self.m._register(again)
        self.strip.online = False
        self.assertEqual(self.m.drops.count("wled:1"), 0)

    def test_nothing_is_saved(self):
        self.drop_and_return(times=3)
        self.assertNotIn("drops", json.dumps(self.config.data))

    def test_the_monitor_looks_for_a_sleep(self):
        source = (Path(__file__).parent.parent / "glowstage" / "manager.py").read_text(encoding="utf-8")
        monitor = source[source.index("def _monitor"):source.index("def report_error")]
        self.assertIn("self.drops.look()", monitor)

    def test_counting_adds_nothing_to_a_frame(self):
        """Only the setting of `online` counts; reading it and sending frames never touch the log."""
        source = (Path(__file__).parent.parent / "glowstage" / "devices" / "base.py").read_text(encoding="utf-8")
        getter = source[source.index("def online(self) -> bool:"):source.index("@online.setter")]
        self.assertEqual(getter.count("return"), 1)
        self.assertNotIn("drops", getter)


def fake_app(folder, lights, drops_log=None):
    config = Config(Path(folder) / "config.json")
    manager = SimpleNamespace(devices={d.id: d for d in lights})
    if drops_log is not None:
        manager.drops = drops_log
    return SimpleNamespace(config=config, manager=manager)


class CheckMySetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.clock = Clock(time.time())
        self.log = DropLog(self.clock)
        self.probes = Probes(now=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, *lights):
        app = fake_app(self.tmp.name, lights, self.log)
        self.addCleanup(setattr, app.config, "closed", True)
        return app

    def drop(self, dev_id, times):
        for _ in range(times):
            self.log.record(dev_id)
            self.clock.advance(60)

    def test_a_light_with_trouble_gets_its_row(self):
        self.drop("wled:1", 7)
        rows = setup_check.check_drops(self.app(Light("wled:1", name="Desk strip")), self.probes)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r.level, r.title), (WARN, "Connection: Desk strip"))
        self.assertRegex(r.text, r"^Desk strip lost its connection 7 times (today|in the last 24 hours) \(last (at|yesterday at) \d\d:\d\d\)\.$")
        self.assertEqual(r.tip, setup_check.DROP_TIPS["wled"])
        self.assertIsNone(r.action)

    def test_the_words_when_it_all_happened_today(self):
        stamp = time.mktime((2026, 11, 30, 21, 0, 0, 0, 0, -1))
        self.clock.now = stamp
        self.drop("wled:1", 7)
        self.clock.now = time.mktime((2026, 11, 30, 21, 20, 0, 0, 0, -1))
        row = setup_check.check_drops(self.app(Light("wled:1", name="Desk strip")), Probes(now=self.clock))[0]
        self.assertEqual(row.text, "Desk strip lost its connection 7 times today (last at 21:06).")

    def test_yesterday_is_said(self):
        self.clock.now = time.mktime((2026, 11, 29, 21, 0, 0, 0, 0, -1))
        self.drop("wled:1", 4)
        self.clock.now = time.mktime((2026, 11, 30, 8, 0, 0, 0, 0, -1))
        row = setup_check.check_drops(self.app(Light("wled:1", name="Desk strip")), Probes(now=self.clock))[0]
        self.assertEqual(row.text, "Desk strip lost its connection 4 times in the last 24 hours (last yesterday at 21:03).")

    def test_two_drops_are_not_trouble(self):
        self.drop("wled:1", 2)
        self.assertIsNone(setup_check.check_drops(self.app(Light("wled:1")), self.probes))

    def test_a_hidden_or_removed_light_has_no_row(self):
        self.drop("wled:1", 5)
        self.drop("wled:2", 5)
        app = self.app(Light("wled:1"))                        # (wled:2 is gone from the app)
        app.config["hidden"].append("wled:1")
        self.assertIsNone(setup_check.check_drops(app, self.probes))

    def test_an_app_without_the_log_has_no_row(self):
        app = fake_app(self.tmp.name, [Light("wled:1")])
        self.addCleanup(setattr, app.config, "closed", True)
        self.assertIsNone(setup_check.check_drops(app, self.probes))

    def test_each_light_has_its_own_row_and_tip(self):
        for dev_id in ("wled:1", "hue:1", "openrgb:1"):
            self.drop(dev_id, 3)
        app = self.app(Light("wled:1", "wled"), Light("hue:1", "hue"), Light("openrgb:1", "openrgb"), Light("wled:2", "wled"))
        rows = setup_check.check_drops(app, self.probes)
        self.assertEqual([r.id for r in rows], ["drops_wled:1", "drops_hue:1", "drops_openrgb:1"])
        self.assertEqual([r.tip for r in rows], [setup_check.drop_tip(k) for k in ("wled", "hue", "openrgb")])

    def test_it_runs_with_the_other_checks_and_comes_after_the_lights(self):
        keys = [c[0] for c in setup_check.CHECKS]
        self.assertEqual(keys[keys.index("lights") + 1], "drops")
        self.drop("wled:1", 3)
        app = self.app(Light("wled:1", name="Desk strip"))
        run = setup_check.Run(app, self.probes, checks=tuple(c for c in setup_check.CHECKS if c[0] == "drops"))
        run.start()
        self.assertTrue(run.wait(5))
        state = run.state()
        self.assertEqual([r["id"] for r in state["rows"]], ["drops_wled:1"])
        self.assertEqual(state["rows"][0]["word"], "Look at")
        self.assertIn("Desk strip lost its connection 3 times", state["text"])

    def test_the_tips_say_nothing_secret(self):
        for tip in setup_check.DROP_TIPS.values():
            self.assertNotRegex(tip, r"https?://|\d+\.\d+\.\d+\.\d+")


class Tips(unittest.TestCase):
    NETWORK = ("wled", "hue", "govee", "lifx", "wiz", "yeelight", "shelly", "twinkly", "magichome", "nanoleaf", "elgato", "homeassistant", "dmx")

    def test_every_network_light_is_told_about_a_fixed_address(self):
        for kind in self.NETWORK:
            with self.subTest(kind):
                self.assertIn("fixed address in your router (a DHCP reservation)", setup_check.drop_tip(kind))

    def test_every_light_the_app_can_reach_over_the_network_has_a_tip_with_one(self):
        for kind in drivers():
            with self.subTest(kind):
                self.assertIn("fixed address", setup_check.drop_tip(kind))

    def test_wled(self):
        tip = setup_check.drop_tip("wled")
        for words in ("WiFi sleep", "2.4 GHz", "near the router"):
            self.assertIn(words, tip)

    def test_hue(self):
        tip = setup_check.drop_tip("hue")
        for words in ("network cable", "Zigbee channel", "Wi-Fi"):
            self.assertIn(words, tip)

    def test_the_other_brands_talk_about_the_signal(self):
        for kind in ("govee", "lifx", "wiz", "yeelight", "shelly", "twinkly", "magichome"):
            with self.subTest(kind):
                self.assertIn("Wi-Fi signal", setup_check.drop_tip(kind))

    def test_usb_devices_get_another_port_not_a_hub(self):
        for kind in ("openrgb", "qmk", "razer", "steelseries"):
            with self.subTest(kind):
                tip = setup_check.drop_tip(kind)
                self.assertIn("another USB port", tip)
                self.assertIn("not on a hub", tip)
                self.assertNotIn("router", tip)

    def test_a_kind_it_doesn_t_know_gets_the_network_words(self):
        self.assertEqual(setup_check.drop_tip("newbrand"), setup_check.DROP_TIPS["network"])

    def test_the_tips_are_plain_sentences(self):
        for kind, tip in setup_check.DROP_TIPS.items():
            with self.subTest(kind):
                self.assertTrue(tip.endswith("."))
                self.assertTrue(tip[0].isupper())
                self.assertNotIn("  ", tip)

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_home_says_the_same_words(self):
        """DROP_TIPS in app.js and the ones in setup_check.py are one text (the block is cut out and run with Node)."""
        start = APP_JS.index("const DROP_FIXED")
        end = APP_JS.index("const dropTip")
        out = subprocess.run(["node", "-"], input=APP_JS[start:end] + "\nconsole.log(JSON.stringify(DROP_TIPS));",
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(json.loads(out), setup_check.DROP_TIPS)


class AwayTellsTheLog(unittest.TestCase):
    def test_sleep_and_wake_reach_the_log(self):
        from glowstage.away import Away
        calls = []
        manager = SimpleNamespace(drops=SimpleNamespace(sleeping=calls.append), config={"settings": {}})
        away = Away(manager)
        away.set("locked", True)
        away.set("asleep", True)
        away.set("asleep", False)
        self.assertEqual(calls, [True, False])             # (locking the screen says nothing about the lights)

    def test_a_manager_without_the_log_is_fine(self):
        from glowstage.away import Away
        Away(SimpleNamespace(config={"settings": {}})).set("asleep", True)


class HomeNote(unittest.TestCase):
    """The window, read as source like the other UI tests."""

    def test_it_only_shows_what_the_app_sends(self):
        body = APP_JS[APP_JS.index("function droppingLights"):APP_JS.index("function openDropAdvice")]
        self.assertIn("d.drops && d.drops.until > now", body)       # (gone when the oldest drops age out, even if nothing else changed)

    def test_the_note_is_quiet(self):
        note = APP_JS[APP_JS.index("function dropsNote"):APP_JS.index("function renderHomeNotes")]
        self.assertIn('class: "note card note-drops"', note)
        self.assertNotIn("note-offline", note)                       # (no warning color for a light that works now)
        self.assertNotIn("var(--warn)", note)
        self.assertIn('role: "status"', note)
        self.assertIn('"aria-level": "2"', note)

    def test_no_alarm_color_in_the_css(self):
        css = (UI / "style.css").read_text(encoding="utf-8")
        for rule in re.findall(r"[^}\n]*note-drops[^{]*\{[^}]*\}", css):
            self.assertNotRegex(rule, r"--warn|--bad|--danger|red")

    def test_the_words(self):
        self.assertIn("keeps dropping off", APP_JS)
        self.assertIn("keep dropping off", APP_JS)
        self.assertIn("Dropped ${lights[0].drops.count} times", APP_JS)
        self.assertIn('"What to do"', APP_JS)

    def test_the_buttons_name_their_light_for_a_screen_reader(self):
        note = APP_JS[APP_JS.index("function dropsNote"):APP_JS.index("function renderHomeNotes")]
        self.assertIn("What to do about ${lights[0].name} dropping off", note)
        self.assertIn('"aria-label": "Close this note"', note)

    def test_the_advice_opens_a_dialog_that_leads_to_check_my_setup(self):
        advice = APP_JS[APP_JS.index("function openDropAdvice"):APP_JS.index("function dropsNote")]
        self.assertIn("openModal(", advice)
        self.assertIn('ok: "Check my setup"', advice)
        self.assertIn("openCheck()", advice)
        self.assertIn('go("setup")', advice)
        self.assertIn("dropTip(d)", advice)
        self.assertIn('role: "list"', advice)

    def test_it_is_part_of_the_notes_and_redrawn_when_it_changes(self):
        notes = APP_JS[APP_JS.index("function renderHomeNotes"):]
        self.assertIn("showDrops ? dropsNote(dropping) : null", notes)
        self.assertIn("showDrops && dropping.map", notes)            # (in the signature that decides whether to rebuild)
        self.assertIn("S.dropsClosed", APP_JS)

    def test_the_focus_survives_a_redraw_like_the_other_notes(self):
        notes = APP_JS[APP_JS.index("function renderHomeNotes"):]
        self.assertIn("const keep = had &&", notes)

    def test_the_advice_dialog_says_nothing_is_saved(self):
        self.assertIn("nothing is saved or sent", APP_JS)

    def test_the_css_rule_exists(self):
        css = (UI / "style.css").read_text(encoding="utf-8")
        self.assertIn(".note-drops", css)


class Preview(unittest.TestCase):
    def test_the_mock_has_the_flag(self):
        self.assertIn("/[?&]drops\\b/.test(location.search)", MOCK_JS)
        self.assertIn("?drops ", MOCK_JS)
        block = MOCK_JS[MOCK_JS.index("if (/[?&]drops\\b/"):]
        block = block[:block.index("nopresets")]
        self.assertIn('d.id === "wled:1"', block)
        self.assertIn("count: 7", block)
        self.assertIn("until:", block)

    def test_the_mock_check_has_the_row(self):
        self.assertIn("drops_wled:1", MOCK_JS)
        self.assertIn("Desk strip lost its connection 7 times today", MOCK_JS)

    def test_the_count_is_never_sent_or_saved_by_the_app_code(self):
        source = Path(drops.__file__).read_text(encoding="utf-8")
        for word in ("urllib", "requests", "socket", "open(", "json", "config"):
            self.assertNotIn(word, source.split('"""', 2)[2])


if __name__ == "__main__":
    unittest.main()
