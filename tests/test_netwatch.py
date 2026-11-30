"""One light that shows the internet is down (netwatch.py). Nothing here asks Windows (the connection and the
clock are stand-ins), except one test that only reads and is skipped when this isn't Windows."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import netwatch, signals
from glowstage.api import Api
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.netwatch import DIM, DIM_LEAST, DOWN_AFTER, NLM_IPV4_INTERNET, NLM_IPV6_INTERNET, NetWatch, has_internet
from glowstage.state import LightState
from tests import test_lock_keys as lk

UP, DOWN = NLM_IPV4_INTERNET, 0x10          # (internet; only the local network)
ORANGE_RED = "#ff2800"


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now = 1000.0
        self.flags = UP
        self.asked = 0
        self.nw = self.m.netwatch = NetWatch(self.m, connectivity=self.ask, clock=lambda: self.now, threaded=False)
        self.lamp = lk.Keyboard("wled:1", "wled", 10)
        self.lamp.name = "Desk strip"
        self.m._register(self.lamp)
        self.sent = []
        self.m.workers[self.lamp.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 60})
        self.settings(net_watch=True, net_watch_light=self.lamp.id)

    def tearDown(self):
        self.nw.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def ask(self):
        self.asked += 1
        if isinstance(self.flags, Exception):
            raise self.flags
        return self.flags

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def look(self, seconds=0.0, flags=None):
        """Time passes, and the connection is looked at."""
        self.now += seconds
        if flags is not None:
            self.flags = flags
        return self.nw.poll()

    def down_for(self, seconds):
        """The internet goes down and is looked at every 5 seconds for this long."""
        self.look(0, DOWN)
        for _ in range(int(seconds // 5)):
            self.look(5)


class Waiting(Setup):
    def test_nothing_changes_while_the_internet_is_there(self):
        self.assertEqual(self.look(), "up")
        self.look(60)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.nw.painted)

    def test_only_after_twenty_seconds_without_internet(self):
        self.look(0, DOWN)
        for _ in range(3):                      # 5, 10, 15 seconds
            self.look(5)
            self.assertEqual(self.sent, [])
        self.assertEqual(self.nw.state, "down")
        self.look(5)                            # 20
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.nw.painted, self.lamp.id)
        self.assertEqual(DOWN_AFTER, 20.0)

    def test_a_blip_changes_nothing(self):
        self.down_for(15)
        self.look(5, UP)
        self.assertEqual(self.sent, [])
        self.look(5, DOWN)                      # (the count starts again)
        self.look(15)
        self.assertEqual(self.sent, [])
        self.look(5)
        self.assertEqual(len(self.sent), 1)

    def test_back_at_once_when_the_internet_is_back(self):
        self.down_for(25)
        self.assertTrue(self.nw.painted)
        self.look(1, UP)
        self.assertIsNone(self.nw.painted)
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])
        self.assertEqual(self.sent[-1].color, "#00ff00")

    def test_a_down_and_up_again_shows_it_again(self):
        self.down_for(25)
        self.look(1, UP)
        self.down_for(25)
        self.assertEqual([s.color for s in self.sent], [ORANGE_RED, "#00ff00", ORANGE_RED])

    def test_either_internet_flag_counts(self):
        self.assertTrue(has_internet(NLM_IPV4_INTERNET))
        self.assertTrue(has_internet(NLM_IPV6_INTERNET))
        self.assertTrue(has_internet(NLM_IPV6_INTERNET | 0x100))
        self.assertFalse(has_internet(0))                   # disconnected
        self.assertFalse(has_internet(0x10 | 0x20 | 0x100 | 0x200))   # (a network, but no internet)

    def test_ipv6_only_is_internet(self):
        self.look(0, NLM_IPV6_INTERNET)
        self.look(60)
        self.assertEqual(self.sent, [])


class TheColor(Setup):
    def shown(self):
        self.down_for(25)
        return self.sent[-1]

    def test_a_steady_dim_orange_red_on_the_light(self):
        st = self.shown()
        self.assertEqual((st.color, st.mode, st.on, st.pulse), (ORANGE_RED, "color", True, 0))
        self.assertEqual(st.brightness, DIM)

    def test_never_brighter_than_the_light_itself(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 20})
        self.assertEqual(self.shown().brightness, 20)

    def test_a_very_dim_light_still_shows_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 3})
        self.assertEqual(self.shown().brightness, DIM_LEAST)

    def test_an_effect_light_shows_a_plain_color(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow", "pulse": 40})
        st = self.shown()
        self.assertEqual((st.mode, st.color, st.pulse), ("color", ORANGE_RED, 0))

    def test_orange_with_colour_blind_friendly_signals(self):
        self.settings(colorblind_signals=True)
        self.assertEqual(self.shown().color, "#ff6900")
        self.assertEqual(signals.pick("offline", True), (255, 105, 0))

    def test_switching_colour_blind_signals_changes_what_is_resent(self):
        self.down_for(25)
        self.settings(colorblind_signals=True)              # (the next time the light is sent its look: a key overlay, the night limit)
        self.assertEqual(self.m.micmute.effective(self.lamp.id, self.m.states[self.lamp.id]).color, "#ff6900")
        self.settings(colorblind_signals=False)
        self.assertEqual(self.m.micmute.effective(self.lamp.id, self.m.states[self.lamp.id]).color, ORANGE_RED)

    def test_the_saved_state_is_never_changed(self):
        self.down_for(25)
        self.assertEqual(self.m.states[self.lamp.id].color, "#00ff00")
        self.assertEqual(self.m.states[self.lamp.id].brightness, 60)


class GivingTheLightBack(Setup):
    def test_switching_it_off_gives_the_light_back(self):
        self.down_for(25)
        self.settings(net_watch=False)
        self.nw.changed()
        self.assertEqual(self.sent[-1].color, "#00ff00")
        self.assertIsNone(self.nw.painted)
        self.assertEqual(self.nw.state, "off")

    def test_choosing_no_light_gives_it_back(self):
        self.down_for(25)
        self.settings(net_watch_light="")
        self.nw.changed()
        self.assertEqual(self.sent[-1].color, "#00ff00")
        self.assertIsNone(self.nw.painted)

    def test_choosing_another_light_moves_it_at_once(self):
        other = lk.Keyboard("wled:2", "wled", 10)
        self.m._register(other)
        self.m.workers[other.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[other.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
        self.down_for(25)
        asked = self.asked
        self.settings(net_watch_light=other.id)
        self.nw.changed()
        self.assertEqual([s.color for s in self.sent[-2:]], ["#00ff00", ORANGE_RED])
        self.assertEqual(self.nw.painted, other.id)
        self.assertEqual(self.asked, asked)                 # (no question to Windows for that)

    def test_the_app_ending_gives_the_light_back(self):
        self.down_for(25)
        self.nw.stop()
        self.assertEqual(self.sent[-1].color, "#00ff00")
        self.assertIsNone(self.nw.painted)

    def test_after_the_app_ends_nothing_is_taken_again(self):
        self.nw.stop()
        self.look(0, DOWN)
        self.look(30)
        self.assertEqual(self.sent, [])

    def test_a_light_that_is_gone_is_not_used(self):
        self.settings(net_watch_light="nothing:here")
        self.assertEqual(self.nw.light_id(), "")
        self.assertFalse(self.nw.wanted())
        self.assertEqual(self.look(), "off")

    def test_nothing_is_asked_while_it_is_off(self):
        self.settings(net_watch=False)
        self.nw.poll()
        self.nw.poll()
        self.assertEqual(self.asked, 0)

    def test_nothing_is_asked_without_a_light(self):
        self.settings(net_watch_light="")
        self.nw.poll()
        self.assertEqual(self.asked, 0)


class CantTell(Setup):
    def test_a_failing_call_says_cant_tell_and_does_nothing(self):
        self.flags = OSError("0x80004005")
        self.assertEqual(self.look(), "unknown")
        self.look(60)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.nw.describe()["text"], "Internet: can't tell on this PC")

    def test_something_other_than_oserror_is_the_same(self):
        self.flags = AttributeError("module 'ctypes' has no attribute 'WinDLL'")
        self.assertEqual(self.look(), "unknown")
        self.assertEqual(self.sent, [])

    def test_the_light_is_given_back_when_windows_stops_answering(self):
        self.down_for(25)
        self.assertTrue(self.nw.painted)
        self.look(5, OSError("gone"))
        self.assertIsNone(self.nw.painted)
        self.assertEqual(self.sent[-1].color, "#00ff00")

    def test_it_counts_from_the_start_when_windows_answers_again(self):
        self.flags = OSError("gone")
        self.look(5)
        self.look(5, DOWN)
        self.look(15)
        self.assertEqual(self.sent, [])
        self.look(5)
        self.assertEqual(len(self.sent), 1)

    def test_the_reader_raises_nothing_but_oserror_when_windows_is_missing(self):
        from unittest import mock
        with mock.patch("glowstage.micmute._com", side_effect=AttributeError("no WinDLL here")):
            with self.assertRaises(OSError):
                netwatch.read_connectivity()


class RulesOfAHeldLight(Setup):
    def test_a_light_that_is_off_stays_off(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": "#00ff00"})
        self.down_for(60)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.nw.painted)

    def test_a_light_that_is_switched_on_meanwhile_gets_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": "#00ff00"})
        self.down_for(30)
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 50})
        self.look(5)
        self.assertEqual(self.sent[-1].color, ORANGE_RED)

    def test_a_light_that_is_left_alone_is_left_alone(self):
        self.m.config.data["locked"] = [self.lamp.id]
        self.down_for(60)
        self.assertEqual(self.sent, [])

    def test_a_light_that_is_off_line_waits(self):
        self.lamp.online = False
        self.down_for(30)
        self.assertEqual(self.sent, [])
        self.lamp.online = True
        self.look(5)
        self.assertEqual(self.sent[-1].color, ORANGE_RED)

    def test_the_light_that_shows_a_muted_microphone_keeps_the_mute(self):
        self.m.micmute.painted = self.lamp.id
        self.down_for(60)
        self.assertEqual(self.sent, [])
        self.m.micmute.painted = None

    def test_an_effect_doesnt_draw_over_it(self):
        self.lamp.streaming = True
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.down_for(25)
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.look(1, UP)
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])

    def test_a_program_pulse_does_not_go_over_it(self):
        self.down_for(25)
        self.assertEqual(self.m.attention._takeable([self.lamp.id]), [])
        self.look(1, UP)
        self.assertEqual(self.m.attention._takeable([self.lamp.id]), [self.lamp.id])

    def test_the_night_limit_and_key_overlays_resend_the_warning_not_the_look(self):
        self.down_for(25)
        real = self.m.states[self.lamp.id]
        shown = self.m.micmute.effective(self.lamp.id, real)
        self.assertEqual((shown.color, shown.brightness), (ORANGE_RED, DIM))
        self.assertIs(self.m.micmute.effective("other:light", real), real)       # (other lights: their own look)
        self.look(1, UP)
        self.assertIs(self.m.micmute.effective(self.lamp.id, real), real)

    def test_a_light_that_comes_back_online_is_dim_again(self):
        self.down_for(25)
        self.sent.clear()
        self.nw.repaint(self.lamp.id)
        self.assertEqual([s.color for s in self.sent], [ORANGE_RED])
        self.nw.repaint("other:light")
        self.assertEqual(len(self.sent), 1)

    def test_a_balance_window_keeps_its_white(self):
        self.m._white[self.lamp.id] = LightState.from_dict({"on": True, "color": "#ffffff"})
        self.down_for(25)
        self.assertEqual(self.sent, [])         # (the color comes when it closes; the light is still ours)
        self.assertEqual(self.nw.painted, self.lamp.id)


class SharingTheLightWithTheMute(Setup):
    def test_the_internet_coming_back_does_not_wipe_the_red_of_the_mute(self):
        self.down_for(25)
        self.m.micmute.painted = self.lamp.id           # (the microphone got muted: this light is red now)
        self.sent.clear()
        self.look(1, UP)
        self.assertIsNone(self.nw.painted)
        self.assertEqual(self.sent, [])                 # (nothing is sent over the red)
        self.m.micmute.painted = None

    def test_the_mute_ending_brings_the_warning_back_while_the_internet_is_still_down(self):
        self.down_for(25)
        self.settings(mic_mute_light=self.lamp.id)
        self.m.micmute._show(True)
        self.assertEqual(self.m.micmute.painted, self.lamp.id)
        self.m.micmute._show(False)
        self.assertIsNone(self.m.micmute.painted)
        self.assertEqual((self.sent[-1].color, self.sent[-1].brightness), (ORANGE_RED, DIM))   # (not the light's own green)
        self.look(1, UP)
        self.assertEqual(self.sent[-1].color, "#00ff00")


class ChangedMeanwhile(Setup):
    def test_a_change_by_hand_shows_and_is_not_painted_over(self):
        self.down_for(25)
        mine = self.m.states[self.lamp.id]
        self.m.states[self.lamp.id] = mine.patched({"color": "#0000ff"})    # (the manager sends it itself)
        self.look(5)
        self.assertIsNone(self.nw.painted)
        self.assertEqual(len(self.sent), 1)                  # (only the warning: nothing is sent over the change)
        self.look(60)
        self.assertEqual(len(self.sent), 1)
        self.assertIs(self.m.micmute.effective(self.lamp.id, self.m.states[self.lamp.id]), self.m.states[self.lamp.id])

    def test_the_next_time_it_goes_down_it_is_shown_again(self):
        self.down_for(25)
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"color": "#0000ff"})
        self.look(5)
        self.look(5, UP)
        self.down_for(25)
        self.assertEqual(self.sent[-1].color, ORANGE_RED)
        self.assertEqual(self.sent[-1].brightness, DIM)

    def test_choosing_another_light_after_changing_the_first_gives_the_warning_a_light(self):
        other = lk.Keyboard("wled:2", "wled", 10)
        self.m._register(other)
        self.m.workers[other.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[other.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
        self.down_for(25)
        self.assertEqual(self.nw.painted, self.lamp.id)
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"color": "#123456"})    # (you change the light that shows it)
        self.look(5)
        self.assertIsNone(self.nw.painted)
        self.settings(net_watch_light=other.id)                     # (and then choose another one: the internet is still down)
        self.look(5)
        self.assertEqual(self.nw.painted, other.id)
        self.assertEqual(self.sent[-1].color, ORANGE_RED)

    def test_switching_the_light_off_meanwhile_keeps_it_off(self):
        self.down_for(25)
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"on": False})
        self.look(5)
        self.look(60)
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.nw.painted)

    def test_the_light_show_starting_keeps_the_warning_on_top(self):
        self.down_for(25)
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"mode": "effect", "effect": "music_show"})
        self.look(5)
        self.assertEqual(self.nw.painted, self.lamp.id)
        self.assertEqual(self.sent[-1].color, ORANGE_RED)
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.look(1, UP)
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])


class WhatTheWindowSees(Setup):
    def test_connected_down_for_and_cant_tell(self):
        self.assertEqual(self.nw.describe()["text"], "")                   # (not asked yet)
        self.nw.changed()
        self.assertEqual(self.nw.describe()["text"], "Internet: checking")
        self.look()
        self.assertEqual(self.nw.describe()["text"], "Internet: connected")
        self.look(0, DOWN)
        self.assertEqual(self.nw.describe()["text"], "Internet: down for less than a minute")
        self.look(60)
        self.assertEqual(self.nw.describe()["text"], "Internet: down for 1 minute")
        self.look(60)
        self.assertEqual(self.nw.describe()["text"], "Internet: down for 2 minutes")
        self.assertTrue(self.nw.describe()["shown"])
        self.look(0, OSError("no"))
        self.assertEqual(self.nw.describe()["text"], "Internet: can't tell on this PC")

    def test_nothing_to_say_while_it_is_off(self):
        self.settings(net_watch=False)
        d = self.nw.describe()
        self.assertEqual((d["on"], d["state"], d["text"], d["shown"]), (False, "off", "", False))
        self.assertEqual(self.nw.summary(), "off")

    def test_how_long(self):
        self.assertEqual(netwatch.how_long(10), "less than a minute")
        self.assertEqual(netwatch.how_long(119), "1 minute")
        self.assertEqual(netwatch.how_long(60 * 119), "119 minutes")
        self.assertEqual(netwatch.how_long(3600 * 5), "5 hours")

    def test_the_report_names_it(self):
        self.look()
        self.assertIn(self.lamp.id, self.nw.summary())
        self.assertIn("up", self.nw.summary())


class Settings(Setup):
    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Config(Path(tmp) / "config.json")["settings"]
            self.assertEqual((s["net_watch"], s["net_watch_light"]), (False, ""))

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        s = self.m.config["settings"]
        self.assertTrue(api.set_setting("net_watch", False)["ok"])
        self.assertIs(s["net_watch"], False)
        self.assertFalse(api.set_setting("net_watch", "abc")["ok"])
        self.assertTrue(api.set_setting("net_watch_light", self.lamp.id)["ok"])
        self.assertFalse(api.set_setting("net_watch_light", "nothing:here")["ok"])
        self.assertEqual(s["net_watch_light"], self.lamp.id)
        self.assertTrue(api.set_setting("net_watch_light", "")["ok"])
        self.assertEqual(s["net_watch_light"], "")

    def test_the_manager_has_one_and_stops_it(self):
        real = DeviceManager(Config(Path(self.tmp.name) / "other.json"))
        self.assertIsInstance(real.netwatch, NetWatch)
        real.netwatch.stop()
        real._stop.set()

    def test_switching_it_on_through_the_api_gives_the_light_the_warning_later_not_now(self):
        self.settings(net_watch=False)
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertTrue(api.set_setting("net_watch", True)["ok"])
        self.assertEqual(self.nw.state, "checking")
        self.assertEqual(self.sent, [])


class TheThread(Setup):
    def test_the_thread_only_runs_while_it_is_wanted(self):
        nw = NetWatch(self.m, connectivity=self.ask, clock=lambda: self.now)       # (a real thread, with the stand-in connection)
        try:
            self.settings(net_watch=False)
            nw.sync()
            self.assertFalse(nw.running())
            self.settings(net_watch=True)
            nw.sync()
            self.assertTrue(nw.running())
            nw._thread.join(0.01)
        finally:
            nw.stop()
            nw._thread.join(5)
        self.assertFalse(nw.running())


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealWindows(unittest.TestCase):
    """Reads the connection once, and the two simple yes-or-no answers next to it. Nothing is changed."""

    def test_the_connection_is_read_and_agrees_with_windows_own_yes_or_no(self):
        import ctypes
        from ctypes import wintypes as wt
        from glowstage.micmute import CLSCTX_ALL, _com, _guid, _interface, _method
        try:
            flags = netwatch.read_connectivity()
        except OSError as e:
            self.skipTest(f"Windows' network list isn't reachable here: {e}")
        self.assertIsInstance(flags, int)
        self.assertEqual(flags & ~netwatch.NLM_KNOWN, 0)
        with _com():
            manager = ctypes.c_void_p()
            ole = ctypes.WinDLL("ole32")
            self.assertGreaterEqual(ole.CoCreateInstance(ctypes.byref(_guid(netwatch.CLSID_NETWORK_LIST_MANAGER)), None, CLSCTX_ALL,
                                                         ctypes.byref(_guid(netwatch.IID_NETWORK_LIST_MANAGER)), ctypes.byref(manager)), 0)
            with _interface(manager.value):
                to_internet = ctypes.c_short(0)
                _method(manager.value, 11, ctypes.POINTER(ctypes.c_short))(ctypes.byref(to_internet))     # get_IsConnectedToInternet
        print(f"\n[netwatch] GetConnectivity = 0x{flags:X}, IsConnectedToInternet = {bool(to_internet.value)}")
        self.assertEqual(has_internet(flags), bool(to_internet.value))


if __name__ == "__main__":
    unittest.main()
