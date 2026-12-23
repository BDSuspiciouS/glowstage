"""Signals on the keys of a per-key keyboard (signalkeys.py): busy, internet down, rain on the way and a low battery, each on a
key of its own, in the signal colors, on top of any look. Windows, the network, the forecast and the battery are stand-ins;
the keyboards are fakes that record what they are sent (the same ones as the lock keys' tests). No thread is started, no real
key, microphone or light is touched."""

import re
import tempfile
from collections import Counter
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import gamekeys, hotkeyglow, lockkeys, micmute, signalkeys, signals, timerkeys, volume
from glowstage.api import Api
from glowstage.battery import BatteryEase, Power
from glowstage.busy import Busy
from glowstage.colors import scale
from glowstage.config import DEFAULTS, Config
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.netwatch import NLM_IPV4_INTERNET, NetWatch
from glowstage.rainwatch import RainWatch
from glowstage.state import LightState
from tests import test_lock_keys as lk
from tests.test_rain import BASE, Forecast

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
LOOK = (10, 20, 30)
UP, DOWN = NLM_IPV4_INTERNET, 0x10
PLUGGED, LOW = Power(True, True, 80), Power(True, False, 12)


def pixel(dev, key):
    return signalkeys.key_leds(dev)[key]


class Rig(unittest.TestCase):
    """One manager, one GX87, the four watchers with their fakes, the signal keys switched on and no light for any signal."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = m = DeviceManager(self.config)
        self.kb = lk.qmk()
        self.kb.group = "room"              # (not a PC light: the battery's own light isn't the keyboard)
        m._register(self.kb)
        self.sent = []
        m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st), busy=False)
        m._applied.add(self.kb.id)
        m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00"})
        self.now, self.wall, self.flags, self.power = 1000.0, float(BASE), UP, PLUGGED
        self.fc = Forecast(self)
        self.b = m.busy = Busy(m, in_call=lambda: False, clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        self.nw = m.netwatch = NetWatch(m, connectivity=lambda: self.flags, clock=lambda: self.now, threaded=False)
        self.rw = m.rainwatch = RainWatch(m, fetch=self.fc, place=lambda: (52.37, 4.89), clock=lambda: self.now,
                                          wall=lambda: self.wall, threaded=False)
        self.bat = m.battery = BatteryEase(m, power=lambda: self.power, threaded=False)
        self.sk = m.signalkeys
        self.settings(signal_keys=True)

    def tearDown(self):
        for part in (self.b, self.nw, self.rw, self.bat, self.m.micmute, self.m.locks):
            part.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)
        self.sk.changed()

    def frame(self, dev=None, brightness=100):
        """One frame of the engine on this light, its look drawing LOOK everywhere."""
        dev = dev or self.kb
        dev.streaming = True
        self.m.states[dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow", "brightness": brightness})
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [LOOK] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return dev.frames[-1]

    def lit(self, **kw):
        """{key: color} of the signal keys that differ from the look in a frame."""
        frame = self.frame(**kw)
        found = signalkeys.key_leds(self.kb)
        look = Counter(frame).most_common(1)[0][0]          # (the look, at the brightness the keyboard has)
        return {k: frame[i] for k, i in found.items() if frame[i] != look}

    def go_busy(self):
        self.b.busy()

    def force_busy(self):
        """Busy as said, the way it is when only a light would take it (a key may not be there to ask for it)."""
        self.b.said = "busy"
        self.b._settle()

    def go_offline(self):
        self.flags = 0
        self.nw.poll()
        self.now += 30
        self.nw.poll()

    def go_rain(self):
        self.fc.steps = [0, 0, 0.5, 0, 0, 0, 0, 0]
        self.settings(rain_watch=True)
        self.rw.poll()
        self.assertEqual(self.rw.state, "soon")

    def go_low(self):
        self.power = LOW
        self.settings(battery_low=15)
        self.bat.check()
        self.assertTrue(self.bat._low_now())


class TheKeys(unittest.TestCase):
    def test_the_list_and_the_defaults(self):
        self.assertEqual(list(signalkeys.KEYS), ["pause", "insert", "home", "pageup", "pagedown", "delete", "end", "printscreen", "esc"])
        self.assertEqual(signalkeys.DEFAULTS, {"signal_keys_busy": "insert", "signal_keys_net": "home",
                                               "signal_keys_rain": "pageup", "signal_keys_battery": "pagedown"})
        self.assertEqual(len(set(signalkeys.DEFAULTS.values())), 4)
        for setting, key in signalkeys.DEFAULTS.items():
            self.assertEqual(DEFAULTS["settings"][setting], key)
        self.assertIs(DEFAULTS["settings"]["signal_keys"], False)

    def test_no_default_key_is_one_another_overlay_uses(self):
        used = set(lockkeys.VK) | set(micmute.KEYS) | set(timerkeys.ROW) | set(volume.ROW) | set(gamekeys.KEYS)
        used_names = {hotkeyglow.VKS.get(k) for k in used} | {v[1] for v in micmute.KEYS.values()} | set(lockkeys.VK.values())
        offered_vks = set()
        for key in signalkeys.DEFAULTS.values():
            offered_vks.add(signalkeys.VKS[key])
        self.assertFalse(offered_vks & {vk for vk in used_names if isinstance(vk, int)})
        # (the number row, F1 to F12 and the arrow keys aren't on the list at all)
        self.assertFalse({"1", "F1", "F12", "Up", "W"} & set(signalkeys.KEYS))
        self.assertFalse({"caps", "num", "scroll"} & set(signalkeys.KEYS))

    def test_each_key_has_a_virtual_key_names_and_a_razer_spot(self):
        for key, (label, vk, names, spot) in signalkeys.KEYS.items():
            with self.subTest(key=key):
                self.assertTrue(label and isinstance(vk, int) and names and len(spot) == 2)

    def test_cleaning_one_key(self):
        self.assertEqual(signalkeys.clean_key(""), "")
        self.assertEqual(signalkeys.clean_key(None), "")
        self.assertEqual(signalkeys.clean_key(" home "), "home")
        for bad in ("capslock", "caps", "F1", "Home!", "1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                signalkeys.clean_key(bad)

    def test_a_key_another_signal_has_is_refused_and_its_own_is_not(self):
        settings = dict(signalkeys.DEFAULTS)
        with self.assertRaisesRegex(ValueError, "already shows internet down"):
            signalkeys.check("signal_keys_busy", "home", settings)
        self.assertEqual(signalkeys.check("signal_keys_busy", "insert", settings), "insert")
        self.assertEqual(signalkeys.check("signal_keys_busy", "", settings), "")
        self.assertEqual(signalkeys.check("signal_keys_busy", "end", settings), "end")
        settings["signal_keys_net"] = ""
        self.assertEqual(signalkeys.check("signal_keys_busy", "home", settings), "home")

    def test_a_file_that_has_a_key_twice_shows_it_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            try:
                m.config["settings"].update(signal_keys=True, signal_keys_busy="end", signal_keys_net="end", signal_keys_rain="nonsense")
                self.assertEqual(m.signalkeys.chosen(), {"busy": "end", "battery": "pagedown"})
            finally:
                m._stop.set()


class Off(Rig):
    def test_nothing_while_it_is_off(self):
        self.go_busy()
        self.settings(signal_keys=False)
        self.assertEqual(self.lit(), {})
        self.assertIsNone(self.sk.overlay(self.kb, 100))
        self.assertFalse(self.b.wanted())

    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            try:
                self.assertFalse(m.signalkeys.enabled())
                self.assertEqual(m.signalkeys.summary(), "off")
            finally:
                m._stop.set()

    def test_no_key_chosen_shows_nothing_for_that_signal(self):
        self.settings(signal_keys_busy="")
        self.force_busy()
        self.assertEqual(self.lit(), {})
        self.assertEqual(self.sk.chosen(), {"net": "home", "rain": "pageup", "battery": "pagedown"})


class Busy_(Rig):
    def test_red_while_busy_on_its_key_only(self):
        self.assertEqual(self.lit(), {})
        self.go_busy()
        self.assertEqual(self.lit(), {"insert": (255, 20, 0)})

    def test_and_gone_when_you_are_free(self):
        self.go_busy()
        self.b.free()
        self.assertEqual(self.lit(), {})

    def test_free_is_green_only_with_that_option(self):
        self.go_busy()
        self.b.free()
        self.assertEqual(self.lit(), {})
        self.settings(busy_free=True)
        self.assertEqual(self.lit(), {"insert": (40, 210, 90)})

    def test_a_timed_busy_ends_on_the_key_too(self):
        self.b.busy(10)
        self.assertEqual(list(self.lit()), ["insert"])
        self.now += 601
        self.wall += 601
        self.b.poll()
        self.assertEqual(self.lit(), {})

    def test_a_call_counts_when_that_option_is_on(self):
        self.settings(busy_call=True)
        self.b._in_call = lambda: True
        self.b.poll(force=True)
        self.assertEqual(list(self.lit()), ["insert"])

    def test_it_works_without_a_light_and_a_key_counts_as_using_it(self):
        self.assertEqual(self.config["settings"].get("busy_light", ""), "")
        self.assertTrue(self.b.wanted())
        self.assertIn("a key of the keyboard", self.b.summary())
        self.go_busy()
        self.assertEqual(self.b.state(), ("busy", "you"))
        self.assertTrue(all(st.color == "#00ff00" for st in self.sent))     # (no light is painted red: the keyboard only gets its own color again, with the key on it)

    def test_without_a_light_or_a_key_it_is_refused_as_before(self):
        self.settings(signal_keys_busy="")
        self.assertFalse(self.b.wanted())
        with self.assertRaisesRegex(ValueError, "Choose a light for busy first"):
            self.b.busy()
        self.settings(signal_keys=False)
        self.assertFalse(self.b.wanted())

    def test_with_a_light_it_still_paints_the_light_too(self):
        light = lk.Keyboard("wled:1", "wled", 10)
        self.m._register(light)
        self.sent2 = []
        self.m.workers[light.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent2.append(st), busy=False)
        self.m.states[light.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00"})
        self.settings(busy_light=light.id)
        self.go_busy()
        self.assertEqual(self.sent2[-1].color, "#ff1400")
        self.assertEqual(list(self.lit()), ["insert"])


class InternetDown(Rig):
    def test_the_key_comes_once_the_internet_has_been_down_a_while(self):
        self.settings(net_watch=True)
        self.flags = 0
        self.nw.poll()
        self.assertEqual(self.lit(), {})             # (a blip isn't shown)
        self.now += 30
        self.nw.poll()
        self.assertEqual(self.lit(), {"home": (255, 40, 0)})

    def test_and_goes_when_it_is_back(self):
        self.settings(net_watch=True)
        self.go_offline()
        self.flags = UP
        self.nw.poll()
        self.assertEqual(self.lit(), {})

    def test_no_light_is_needed_but_the_switch_is(self):
        self.go_offline()                           # (the switch is off: nothing looks at the internet)
        self.assertEqual(self.nw.state, "off")
        self.assertEqual(self.lit(), {})
        self.settings(net_watch=True)
        self.assertTrue(self.nw.wanted())
        self.go_offline()
        self.assertEqual(list(self.lit()), ["home"])

    def test_with_the_key_taken_away_it_isnt_wanted_without_a_light(self):
        self.settings(net_watch=True)
        self.assertTrue(self.nw.wanted())
        self.settings(signal_keys_net="")
        self.assertFalse(self.nw.wanted())

    def test_a_windows_that_cant_tell_shows_nothing(self):
        self.settings(net_watch=True)
        self.go_offline()
        self.nw._read = lambda: (_ for _ in ()).throw(OSError("no"))
        self.nw.poll()
        self.assertEqual(self.nw.state, "unknown")
        self.assertEqual(self.lit(), {})


class Rain(Rig):
    def test_blue_while_rain_is_on_the_way(self):
        self.go_rain()
        self.assertEqual(self.lit(), {"pageup": (70, 130, 255)})

    def test_gone_when_it_is_dry(self):
        self.go_rain()
        self.fc.steps = [0] * 8
        self.now += 700
        self.wall += 700
        self.rw.poll()
        self.assertEqual(self.rw.state, "dry")
        self.assertEqual(self.lit(), {})

    def test_needs_its_switch(self):
        self.fc.steps = [0, 0, 0.5, 0, 0, 0, 0, 0]
        self.rw.poll()
        self.assertEqual(self.rw.state, "off")
        self.assertEqual(self.lit(), {})
        self.assertEqual(self.fc.urls, [])          # (and nothing was asked of the weather service)


class Battery(Rig):
    def test_amber_while_the_battery_is_low(self):
        self.go_low()
        self.assertEqual(self.lit(), {"pagedown": (255, 150, 0)})

    def test_not_while_plugged_in_or_above_the_level(self):
        self.go_low()
        self.power = PLUGGED
        self.bat.check()
        self.assertEqual(self.lit(), {})
        self.power = Power(True, False, 40)
        self.bat.check()
        self.assertEqual(self.lit(), {})

    def test_not_without_a_warning_level(self):
        self.power = LOW
        self.settings(battery_low=0)
        self.bat.check()
        self.assertEqual(self.lit(), {})


class Together_(Rig):
    def test_each_signal_its_own_key_and_all_four_at_once(self):
        self.settings(net_watch=True, battery_low=15)
        self.go_busy()
        self.go_offline()
        self.go_rain()
        self.go_low()
        self.assertEqual(self.lit(), {"insert": (255, 20, 0), "home": (255, 40, 0), "pageup": (70, 130, 255), "pagedown": (255, 150, 0)})

    def test_the_keys_you_choose(self):
        self.settings(signal_keys_busy="esc", signal_keys_net="printscreen")
        self.go_busy()
        self.assertEqual(list(self.lit()), ["esc"])
        self.assertEqual(self.lit()["esc"], (255, 20, 0))

    def test_the_other_keys_keep_the_look(self):
        self.go_busy()
        frame = self.frame()
        at = pixel(self.kb, "insert")
        self.assertTrue(all(c == LOOK for i, c in enumerate(frame) if i != at))


class Colors(Rig):
    def setUp(self):
        super().setUp()
        self.settings(net_watch=True, battery_low=15)

    def everything(self):
        self.go_busy()
        self.go_offline()
        self.go_rain()
        self.go_low()

    def test_the_usual_colors_are_the_colors_of_the_signals(self):
        self.everything()
        got = self.lit()
        self.assertEqual(got["insert"], signals.SIGNALS["busy"][0])
        self.assertEqual(got["home"], signals.SIGNALS["offline"][0])
        self.assertEqual(got["pageup"], signals.SIGNALS["rain"][0])
        self.assertEqual(got["pagedown"], signals.SIGNALS["battery"][0])

    def test_color_blind_variants(self):
        self.everything()
        self.settings(colorblind_signals=True)
        got = self.lit()
        self.assertEqual(got["insert"], (213, 94, 0))
        self.assertEqual(got["home"], (255, 105, 0))
        self.assertEqual(got["pageup"], (70, 130, 255))
        self.assertEqual(got["pagedown"], (255, 150, 0))
        self.assertNotEqual(got["insert"], signals.SIGNALS["busy"][0])

    def test_free_is_blue_for_the_color_blind(self):
        self.settings(busy_free=True, colorblind_signals=True)
        self.go_busy()
        self.b.free()
        self.assertEqual(self.lit(), {"insert": (40, 130, 230)})

    def test_switching_the_setting_recolors_a_plain_color_keyboard(self):
        self.go_busy()
        self.sent.clear()
        self.m.config["settings"]["colorblind_signals"] = True
        self.sk.refresh()
        self.assertTrue(self.sent)                 # (the keyboard got its color again, with the new key color)
        self.assertEqual(self.sk.overlay(self.kb, 100), {pixel(self.kb, "insert"): (213, 94, 0)})


class Priority(Rig):
    """Two overlays that want the same pixel: the lock keys and the mute key win, then the signals, then the rest."""

    def setUp(self):
        super().setUp()
        self.go_busy()
        self.at = pixel(self.kb, "insert")
        self.theirs = (1, 2, 3)

    def draws(self, **kw):
        return self.m.overlay(self.kb, 100)[self.at]

    def test_a_signal_beats_the_game_keys_the_volume_the_timers_and_the_hotkey_keys(self):
        for part in ("gamekeys", "volume", "timerkeys", "hotkeyglow"):
            with self.subTest(part=part), mock.patch.object(getattr(self.m, part), "overlay", lambda dev, level: {self.at: self.theirs}):
                self.assertEqual(self.draws(), (255, 20, 0))

    def test_the_lock_keys_beat_a_signal(self):
        with mock.patch.object(self.m.locks, "overlay", lambda dev, level: {self.at: self.theirs}):
            self.assertEqual(self.draws(), self.theirs)

    def test_the_mute_key_beats_a_signal(self):
        with mock.patch.object(self.m.micmute, "overlay", lambda dev, level: {self.at: self.theirs}):
            self.assertEqual(self.draws(), self.theirs)

    def test_the_real_mute_key_on_the_same_key(self):
        self.settings(mic_mute_key="pause", signal_keys_busy="pause")
        self.m.micmute.lit = True
        self.assertEqual(self.m.overlay(self.kb, 100)[pixel(self.kb, "pause")], (255, 0, 0))
        self.m.micmute.lit = False
        self.assertEqual(self.m.overlay(self.kb, 100)[pixel(self.kb, "pause")], (255, 20, 0))

    def test_other_keys_of_the_other_overlays_stay(self):
        other = pixel(self.kb, "esc")
        with mock.patch.object(self.m.locks, "overlay", lambda dev, level: {other: self.theirs}):
            got = self.m.overlay(self.kb, 100)
        self.assertEqual(got, {self.at: (255, 20, 0), other: self.theirs})

    def test_in_a_frame_too(self):
        with mock.patch.object(self.m.timerkeys, "overlay", lambda dev, level: {self.at: self.theirs}):
            self.assertEqual(self.frame()[self.at], (255, 20, 0))

    def test_the_old_order_of_the_rest_is_unchanged(self):
        self.b.free()
        self.assertIsNone(self.sk.overlay(self.kb, 100))
        with mock.patch.object(self.m.gamekeys, "overlay", lambda dev, level: {self.at: (9, 9, 9)}), \
                mock.patch.object(self.m.hotkeyglow, "overlay", lambda dev, level: {self.at: (8, 8, 8)}):
            self.assertEqual(self.draws(), (8, 8, 8))


class Brightness(Rig):
    def test_at_the_brightness_of_the_keyboard(self):
        self.go_busy()
        self.assertEqual(self.lit(brightness=50), {"insert": scale((255, 20, 0), 0.5)})

    def test_the_night_limit_holds_for_the_key_too(self):
        self.go_busy()
        self.kb.cap = 20
        self.assertEqual(self.lit(brightness=100), {"insert": scale((255, 20, 0), 0.2)})

    def test_a_plain_color_gets_one_frame_with_the_key_at_the_brightness(self):
        self.go_busy()
        self.kb.frames.clear()
        self.kb.colors.clear()
        state = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 40})
        self.kb.show_plain((0, 0, 255), state)
        self.assertEqual(self.kb.colors, [])
        frame = self.kb.frames[-1]
        self.assertEqual(frame[pixel(self.kb, "insert")], scale((255, 20, 0), 0.4))
        self.assertEqual(frame[0], scale((0, 0, 255), 0.4))

    def test_a_plain_color_without_a_signal_is_as_always(self):
        self.kb.colors.clear()
        state = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 40})
        self.kb.show_plain((0, 0, 255), state)
        self.assertEqual(len(self.kb.colors), 1)

    def test_a_change_sends_a_plain_keyboard_its_color_again(self):
        self.sent.clear()
        self.go_busy()
        self.assertEqual(len(self.sent), 1)
        self.b.free()
        self.assertEqual(len(self.sent), 2)
        self.b.poll()
        self.assertEqual(len(self.sent), 2)         # (nothing changed: nothing sent)

    def test_a_keyboard_that_runs_an_effect_is_not_sent_a_plain_color(self):
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.sent.clear()
        self.go_busy()
        self.assertEqual(self.sent, [])


class WhichKeyboards(Rig):
    def test_no_per_key_keyboard_nothing(self):
        self.m.devices.pop(self.kb.id)
        strip = lk.Keyboard("wled:1", "wled", 60)
        self.m._register(strip)
        self.go_busy()
        self.assertIsNone(self.sk.overlay(strip, 100))
        self.assertEqual(self.sk.keyboards(), [])
        self.assertEqual(self.sk.describe()["keyboards"], [])
        self.assertIsNone(self.m.overlay(strip, 100))
        self.assertEqual(self.frame(strip), [LOOK] * 60)

    def test_openrgb_by_the_names_it_gives(self):
        board = lk.openrgb(["Key: Escape", "Key: Insert", "Key: Home", "Key: Space"])
        self.m._register(board)
        self.go_busy()
        self.assertEqual(self.sk.overlay(board, 100), {1: (255, 20, 0)})
        self.assertEqual(self.frame(board)[1], (255, 20, 0))

    def test_openrgb_without_those_names(self):
        board = lk.openrgb(["Key: A", "Key: B"])
        self.m._register(board)
        self.go_busy()
        self.assertIsNone(self.sk.overlay(board, 100))

    def test_razer_grid(self):
        board = lk.razer()
        self.m._register(board)
        self.go_busy()
        self.assertEqual(self.sk.overlay(board, 100), {15 * 6 + 1: (255, 20, 0)})

    def test_other_razer_devices_get_nothing(self):
        self.m._register(lk.razer(type_id="mouse"))
        self.assertEqual([d.id for d in self.sk.capable()], [self.kb.id])

    def test_an_offline_keyboard_is_left_alone(self):
        self.kb.online = False
        self.sent.clear()
        self.go_busy()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.sk.keyboards(), [])

    def test_a_signal_whose_key_the_board_lacks_shows_nothing_there(self):
        board = lk.openrgb(["Key: Escape", "Key: Home"])         # (no Insert)
        self.m._register(board)
        self.go_busy()
        self.assertIsNone(self.sk.overlay(board, 100))


class Describing(Rig):
    def test_describe(self):
        d = self.sk.describe()
        self.assertTrue(d["on"])
        self.assertEqual([k["id"] for k in d["keys"]], list(signalkeys.KEYS))
        self.assertEqual([(s["id"], s["setting"], s["key"]) for s in d["signals"]],
                         [("busy", "signal_keys_busy", "insert"), ("net", "signal_keys_net", "home"),
                          ("rain", "signal_keys_rain", "pageup"), ("battery", "signal_keys_battery", "pagedown")])
        self.assertEqual(d["showing"], [])
        self.assertEqual([k["id"] for k in d["keyboards"]], [self.kb.id])
        self.go_busy()
        self.assertEqual(self.sk.describe()["showing"], ["busy"])

    def test_summary(self):
        self.assertIn("Busy on Insert", self.sk.summary())
        self.assertNotIn("showing", self.sk.summary())
        self.go_busy()
        self.assertIn("showing Busy", self.sk.summary())

    def test_the_state_the_window_gets_carries_it(self):
        api = Api(SimpleNamespace(config=self.config, manager=self.m))
        self.assertIn('"signalKeys"', (Path(signalkeys.__file__).parent / "api.py").read_text(encoding="utf-8").replace("'", '"'))
        self.assertTrue(api.set_setting("signal_keys", False)["ok"])


class Settings(Rig):
    def setUp(self):
        super().setUp()
        self.api = Api(SimpleNamespace(config=self.config, manager=self.m))

    def test_saving_a_key(self):
        self.assertTrue(self.api.set_setting("signal_keys_busy", "end")["ok"])
        self.assertEqual(self.config["settings"]["signal_keys_busy"], "end")
        self.assertTrue(self.api.set_setting("signal_keys_busy", "")["ok"])
        self.assertEqual(self.config["settings"]["signal_keys_busy"], "")

    def test_a_key_not_on_the_list_is_refused(self):
        for bad in ("caps", "scroll", "F5", "q", "Home", "nonsense"):
            with self.subTest(bad=bad):
                r = self.api.set_setting("signal_keys_busy", bad)
                self.assertFalse(r["ok"])
                self.assertIn("Choose a key from the list", r["error"])
        self.assertEqual(self.config["settings"]["signal_keys_busy"], "insert") if "signal_keys_busy" in self.config["settings"] else None

    def test_a_key_used_twice_is_refused(self):
        r = self.api.set_setting("signal_keys_busy", "home")         # (Home is the internet's)
        self.assertFalse(r["ok"])
        self.assertIn("Home already shows internet down", r["error"])
        self.assertNotEqual(self.config["settings"].get("signal_keys_busy"), "home")
        self.assertTrue(self.api.set_setting("signal_keys_net", "")["ok"])
        self.assertTrue(self.api.set_setting("signal_keys_busy", "home")["ok"])
        r = self.api.set_setting("signal_keys_net", "home")
        self.assertFalse(r["ok"])
        self.assertIn("Home already shows busy", r["error"])

    def test_the_switch_is_a_yes_or_no(self):
        self.assertTrue(self.api.set_setting("signal_keys", 1)["ok"])
        self.assertIs(self.config["settings"]["signal_keys"], True)
        self.assertTrue(self.api.set_setting("signal_keys", 0)["ok"])
        self.assertIs(self.config["settings"]["signal_keys"], False)

    def test_a_change_shows_at_once(self):
        self.go_busy()
        self.assertTrue(self.api.set_setting("signal_keys_busy", "end")["ok"])
        self.assertEqual(list(self.lit()), ["end"])
        self.assertTrue(self.api.set_setting("signal_keys", False)["ok"])
        self.assertEqual(self.lit(), {})

    def test_taking_the_key_away_sends_a_plain_keyboard_its_color_again(self):
        # The lit key would stay on a plain color: nothing else sends the keyboard a frame once no key is chosen for it.
        for setting, value in (("signal_keys", False), ("signal_keys_busy", ""), ("signal_keys_busy", "end")):
            with self.subTest(setting=setting, value=value):
                self.api.set_setting("signal_keys", True)
                self.api.set_setting("signal_keys_busy", "insert")
                self.go_busy()
                self.sent.clear()
                self.assertTrue(self.api.set_setting(setting, value)["ok"])
                self.assertGreaterEqual(len(self.sent), 1)
                self.b._reset()

    def test_the_color_blind_switch_recolors_through_the_api(self):
        self.go_busy()
        self.assertTrue(self.api.set_setting("colorblind_signals", True)["ok"])
        self.assertEqual(self.lit(), {"insert": (213, 94, 0)})


class TheWindow(unittest.TestCase):
    """The window is read as source (the real thing runs in a browser): the rows, their names, the search and the mock."""

    @classmethod
    def setUpClass(cls):
        cls.setup = (UI / "setup.js").read_text(encoding="utf-8")
        cls.commands = (UI / "commands.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.api = (ROOT / "glowstage" / "api.py").read_text(encoding="utf-8")

    def block(self):
        start = self.setup.index("function signalKeysRows()")
        return self.setup[start:self.setup.index("\n}\n", start)]

    def test_the_block_is_in_setup_keyboard_next_to_the_other_key_rows(self):
        self.assertLess(self.setup.index("micMuteRows]"), self.setup.index("signalKeysRows]"))
        self.assertLess(self.setup.index("signalKeysRows]"), self.setup.index("volumeRows]"))

    def test_a_switch_and_one_row_per_signal_with_a_name(self):
        block = self.block()
        self.assertIn('keyRow("signal-keys", "Signals on keys"', block)
        self.assertIn('"signal_keys", [', block)
        self.assertIn("(sk.signals || []).map(sig =>", block)
        self.assertIn("`Key for ${sig.label.toLowerCase()}`", block)
        self.assertIn("sig.setting", block)
        self.assertIn('["", "No key"]', block)
        self.assertIn("body: on ? body : []", self.setup)               # (off: only the switch)

    def test_the_texts(self):
        block = self.block()
        for text in ("Signals on keys", "Switch each signal on under Automatic.",
                     "Each key is steady", "the same ${s.colorblind_signals"):
            self.assertIn(text, block)
        for label in ("Busy", "Internet down", "Rain on the way", "Battery low"):
            self.assertIn(f'label: "{label}"', self.mock)

    def test_a_save_that_fails_says_why(self):
        start = self.setup.index("async function saveKeySetting(")
        self.assertIn("toast((r && r.error) || \"Couldn't save that\", true)", self.setup[start:self.setup.index("\n}\n", start)])
        self.assertIn("keyPick(`${sig.label}:`, sig.setting,", self.block())
        pick = self.setup[self.setup.index("const keyPick = "):self.setup.index("async function saveKeySetting(")]
        self.assertIn("saveKeySetting(key, e.target.value)", pick)

    def test_the_window_redraws_when_the_keys_change(self):
        self.assertIn('signalKeys: ["keys", "signals", "keyboards"]', self.setup)

    def test_ctrl_k_finds_it(self):
        self.assertRegex(self.commands, r'name: "Show busy, internet down, rain and low battery on keys of my keyboard", where: "Setup · Keyboard", go: "signal-keys"')
        self.assertIn('"signal-keys"', self.setup)

    def test_the_mock_has_the_flag_the_settings_and_the_duplicate_rule(self):
        self.assertIn("/[?&]signalkeys/.test(location.search)", self.mock)
        self.assertIn("signal_keys_busy: \"insert\"", self.mock)
        self.assertIn("signalKeys:", self.mock)
        self.assertIn("already shows another signal", self.mock)

    def test_the_mock_and_the_app_offer_the_same_keys_and_defaults(self):
        ids = re.findall(r'\{ id: "([a-z]+)", label: "[^"]+" \}', self.mock[self.mock.index("signalKeys:"):self.mock.index("battery: { present")])
        self.assertEqual(ids[:len(signalkeys.KEYS)], list(signalkeys.KEYS))
        for setting, key in signalkeys.DEFAULTS.items():
            self.assertIn(f'setting: "{setting}", key: "{key}"', self.mock)

    def test_the_api_checks_and_tells_the_manager(self):
        self.assertIn("signalkeys.check(key, value", self.api)
        self.assertIn("self._m.signalkeys.changed()", self.api)
        self.assertIn('"signalKeys": self._m.signalkeys.describe()', self.api)
        self.assertIn('"lock_keys", "signal_keys"', self.api)


if __name__ == "__main__":
    unittest.main()
