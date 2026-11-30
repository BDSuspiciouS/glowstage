"""Mute the microphone with a key and see it in the lights (micmute.py). Nothing here touches the
real microphone: Windows is a fake, and SetMute is never called on the real device."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import hotkeys, micmute
from glowstage.api import Api
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.micmute import COMMUNICATIONS, CONSOLE, Microphone, MicMute, clean_key, key_leds
from glowstage.state import LightState
from tests import test_lock_keys as lk

RED, DARK = (255, 0, 0), (0, 0, 0)


class FakeEndpoints:
    """Core Audio as a dict: role -> (device id, muted). Records every SetMute."""

    def __init__(self, console="mic-a", comms="mic-a", muted=False, broken=()):
        self.ids = {CONSOLE: console, COMMUNICATIONS: comms}
        self.state = {console: muted, comms: muted}
        self.broken = set(broken)
        self.sets = []

    def _need(self, what):
        if what in self.broken:
            raise OSError(f"{what} failed")

    def device_id(self, role):
        self._need("id")
        return self.ids[role]

    def get_mute(self, role):
        self._need("get")
        return self.state[self.ids[role]]

    def set_mute(self, role, muted):
        self._need(f"set{role}")
        self.sets.append((self.ids[role], muted))
        self.state[self.ids[role]] = muted


class Toggling(unittest.TestCase):
    def test_one_microphone_is_set_once(self):
        ep = FakeEndpoints()
        self.assertIs(Microphone(ep).toggle(), True)
        self.assertEqual(ep.sets, [("mic-a", True)])

    def test_two_different_microphones_are_both_set(self):
        ep = FakeEndpoints("headset", "webcam")
        self.assertIs(Microphone(ep).toggle(), True)
        self.assertEqual(ep.sets, [("headset", True), ("webcam", True)])
        self.assertIs(Microphone(ep).toggle(), False)
        self.assertEqual(ep.sets[2:], [("headset", False), ("webcam", False)])

    def test_toggle_follows_the_default_microphone(self):
        ep = FakeEndpoints(muted=True)
        mic = Microphone(ep)
        self.assertTrue(mic.muted())
        self.assertIs(mic.toggle(), False)
        self.assertFalse(mic.muted())

    def test_no_microphone_is_not_muted_and_nothing_raises(self):
        ep = FakeEndpoints(broken={"get", "id", f"set{CONSOLE}"})
        mic = Microphone(ep)
        self.assertFalse(mic.muted())
        self.assertIsNone(mic.toggle())
        self.assertEqual(ep.sets, [])

    def test_a_calls_microphone_that_fails_does_not_undo_the_first(self):
        ep = FakeEndpoints("headset", "webcam", broken={f"set{COMMUNICATIONS}"})
        self.assertIs(Microphone(ep).toggle(), True)
        self.assertEqual(ep.sets, [("headset", True)])

    def test_no_separate_calls_microphone_means_just_the_first(self):
        class NoComms(FakeEndpoints):
            def device_id(self, role):
                if role == COMMUNICATIONS:
                    raise OSError("none")
                return super().device_id(role)
        ep = NoComms()
        self.assertIs(Microphone(ep).toggle(), True)
        self.assertEqual(ep.sets, [("mic-a", True)])

    def test_failures_are_logged_once_at_most(self):
        mic = Microphone(FakeEndpoints(broken={"get"}))
        with self.assertLogs("glowstage.micmute", level="DEBUG") as logs:
            for _ in range(20):
                mic.muted()
        self.assertEqual(len(logs.records), 1)

    def test_the_real_reader_never_raises(self):
        # (read-only: GetMute only; Microphone() with the real Core Audio never sets anything here)
        self.assertIsInstance(Microphone().muted(), bool)


class Cleaning(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(clean_key(""), "")
        self.assertEqual(clean_key(None), "")
        self.assertEqual(clean_key(" pause "), "pause")
        with self.assertRaises(ValueError):
            clean_key("f13")

    def test_light(self):
        self.assertEqual(micmute.clean_light(None), "")
        self.assertEqual(micmute.clean_light(" wled:1 "), "wled:1")


class Hotkey(unittest.TestCase):
    def test_it_is_an_action_without_a_key(self):
        self.assertEqual(hotkeys.DEFAULTS["mic_mute"], "")

    def test_the_press_toggles_through_the_manager(self):
        pressed = []
        m = SimpleNamespace(micmute=SimpleNamespace(pressed=lambda: pressed.append(1)))
        hotkeys.Hotkeys(m)._pressed("mic_mute")
        self.assertEqual(pressed, [1])


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.ep = FakeEndpoints()
        self.calls = False
        self.mm = self.m.micmute = MicMute(self.m, Microphone(self.ep), in_call=lambda: self.calls)
        self.kb = lk.qmk()
        self.m._register(self.kb)

    def tearDown(self):
        self.mm.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def stream(self, dev=None, brightness=100):
        dev = dev or self.kb
        dev.streaming = True
        self.m.states[dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                      "brightness": brightness})
        from glowstage.effects import EFFECTS
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [(10, 20, 30)] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return dev.frames[-1]


class TheKey(Setup):
    def test_the_keys_are_found_on_the_gx87(self):
        leds = key_leds(self.kb)
        self.assertTrue({"scroll", "pause", "esc", "caps"} <= set(leds))

    def test_nothing_while_it_is_off(self):
        self.ep.state = {"mic-a": True}
        self.mm.poll()
        self.assertIsNone(self.mm.overlay(self.kb, 100))

    def test_the_key_is_orange_with_colour_blind_friendly_signals(self):
        self.settings(mic_mute_key="scroll", colorblind_signals=True)
        self.ep.state["mic-a"] = True
        self.mm.poll()
        frame = self.stream()
        self.assertEqual(frame[key_leds(self.kb)["scroll"]], (255, 105, 0))
        self.assertEqual(sum(1 for c in frame if c == RED), 0)
        self.settings(colorblind_signals=False)            # (and back, without a restart)
        self.assertEqual(self.stream()[key_leds(self.kb)["scroll"]], RED)

    def test_the_chosen_key_turns_red_while_muted(self):
        self.settings(mic_mute_key="scroll")
        self.ep.state["mic-a"] = True
        self.mm.poll()
        frame = self.stream()
        at = key_leds(self.kb)["scroll"]
        self.assertEqual(frame[at], RED)
        self.assertEqual(sum(1 for c in frame if c == RED), 1)
        self.assertEqual(frame[0], (10, 20, 30))

    def test_and_back_when_unmuted(self):
        self.settings(mic_mute_key="scroll")
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.ep.state["mic-a"] = False
        self.mm.poll()
        self.assertEqual(set(self.stream()), {(10, 20, 30)})

    def test_at_the_brightness_of_the_light_and_in_your_color(self):
        self.settings(mic_mute_key="esc", mic_mute_color="#00ff64")
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.stream(brightness=50)[key_leds(self.kb)["esc"]], (0, 128, 50))

    def test_it_works_together_with_the_lock_keys(self):
        self.settings(mic_mute_key="scroll", lock_keys=True, lock_keys_which=["caps"])
        self.m.locks._on = frozenset({"caps"})
        self.ep.state["mic-a"] = True
        self.mm.poll()
        frame = self.stream()
        leds = lk.find_leds(self.kb)
        self.assertEqual(frame[leds["caps"]], lk.WHITE)
        self.assertEqual(frame[leds["scroll"]], RED)

    def test_on_the_same_key_the_mute_wins(self):
        self.settings(mic_mute_key="scroll", lock_keys=True, lock_keys_which=["scroll"])
        self.m.locks._on = frozenset({"scroll"})
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.stream()[lk.find_leds(self.kb)["scroll"]], RED)

    def test_a_plain_color_gets_one_frame_with_the_key(self):
        self.settings(mic_mute_key="scroll")
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff"})
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.kb.show_plain((0, 0, 255), self.m.states[self.kb.id])
        self.assertEqual(self.kb.frames[-1][key_leds(self.kb)["scroll"]], RED)

    def test_a_plain_color_is_sent_again_when_the_mute_changes(self):
        self.settings(mic_mute_key="scroll")
        sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: sent.append(st))
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff"})
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(len(sent), 1)
        self.mm.poll()
        self.assertEqual(len(sent), 1)          # (nothing changed: nothing sent)
        self.ep.state["mic-a"] = False
        self.mm.poll()
        self.assertEqual(len(sent), 2)

    def test_a_key_the_board_lacks_shows_nothing(self):
        self.settings(mic_mute_key="num")        # (a tenkeyless board)
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(set(self.stream()), {(10, 20, 30)})

    def test_other_lights_are_left_alone(self):
        other = lk.Keyboard("wled:1", "wled", 30)
        self.m._register(other)
        self.settings(mic_mute_key="scroll")
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(set(self.stream(other)), {(10, 20, 30)})


class OnlyDuringACall(Setup):
    def test_muted_without_a_call_shows_nothing(self):
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.ep.state["mic-a"] = True
        self.mm.poll(force=True)
        self.assertFalse(self.mm.lit)
        self.assertTrue(self.mm.muted)

    def test_muted_during_a_call_shows_it(self):
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.ep.state["mic-a"] = True
        self.calls = True
        self.mm.poll(force=True)
        self.assertTrue(self.mm.lit)

    def test_a_call_without_the_mute_shows_nothing(self):
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.calls = True
        self.mm.poll(force=True)
        self.assertFalse(self.mm.lit)

    def test_the_call_goes_away_and_so_does_the_red(self):
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.ep.state["mic-a"] = True
        self.calls = True
        self.mm.poll(force=True)
        self.calls = False
        self.mm.poll(force=True)
        self.assertFalse(self.mm.lit)

    def test_without_the_option_a_call_is_not_needed(self):
        self.settings(mic_mute_key="scroll")
        self.ep.state["mic-a"] = True
        self.mm.poll(force=True)
        self.assertTrue(self.mm.lit)

    def test_the_registry_is_asked_at_most_every_couple_of_seconds(self):
        asked = []
        self.mm._in_call = lambda: asked.append(1) or True
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.ep.state["mic-a"] = True
        for _ in range(10):
            self.mm.poll()
        self.assertEqual(len(asked), 1)

    def test_a_failing_call_check_means_no_call(self):
        def boom():
            raise OSError("registry")
        self.mm._in_call = boom
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.ep.state["mic-a"] = True
        self.mm.poll(force=True)
        self.assertFalse(self.mm.lit)


class TheLight(Setup):
    def setUp(self):
        super().setUp()
        self.lamp = lk.Keyboard("wled:1", "wled", 10)
        self.m._register(self.lamp)
        self.sent = []
        self.m.workers[self.lamp.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 60})
        self.settings(mic_mute_light=self.lamp.id)

    def test_red_while_muted_and_its_own_look_when_not(self):
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual((self.sent[-1].color, self.sent[-1].mode, self.sent[-1].on, self.sent[-1].brightness),
                         ("#ff0000", "color", True, 60))
        self.ep.state["mic-a"] = False
        self.mm.poll()
        self.assertEqual(self.sent[-1].color, "#00ff00")
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])

    def test_orange_instead_of_red_with_colour_blind_friendly_signals_and_live(self):
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.sent[-1].color, "#ff0000")
        self.settings(colorblind_signals=True)             # (switched on while the mute shows: at the next look)
        self.mm.poll()
        self.assertEqual(self.sent[-1].color, "#ff6900")
        self.settings(colorblind_signals=False)
        self.mm.poll()
        self.assertEqual(self.sent[-1].color, "#ff0000")

    def test_a_color_you_picked_is_kept_with_colour_blind_friendly_signals(self):
        self.settings(colorblind_signals=True, mic_mute_color="#ff0000")
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.sent[-1].color, "#ff0000")

    def test_the_saved_state_is_never_changed(self):
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.m.states[self.lamp.id].color, "#00ff00")

    def test_an_effect_doesnt_draw_over_the_red(self):
        self.lamp.streaming = True
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.ep.state["mic-a"] = False
        self.mm.poll()
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])

    def test_a_light_that_is_off_shows_it_too(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": "#00ff00"})
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertTrue(self.sent[-1].on)
        self.ep.state["mic-a"] = False
        self.mm.poll()
        self.assertFalse(self.sent[-1].on)

    def test_a_light_that_is_left_alone_is_left_alone(self):
        self.m.config.data["locked"] = [self.lamp.id]
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.sent, [])

    def test_a_light_that_is_gone_is_not_asked_for(self):
        self.settings(mic_mute_light="nothing:here")
        self.assertEqual(self.mm.light_id(), "")
        self.assertFalse(self.mm.wanted())

    def test_choosing_another_light_gives_the_first_one_back(self):
        other = lk.Keyboard("wled:2", "wled", 10)
        self.m._register(other)
        self.m.workers[other.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[other.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff"})
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.settings(mic_mute_light=other.id)
        self.mm.changed()
        self.assertEqual([s.color for s in self.sent[-2:]], ["#00ff00", "#ff0000"])

    def test_switching_it_off_gives_the_light_back(self):
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.settings(mic_mute_light="")
        self.mm.changed()
        self.assertEqual(self.sent[-1].color, "#00ff00")
        self.assertFalse(self.mm.lit)

    def test_the_app_ending_gives_the_light_back(self):
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.mm.stop()
        self.assertEqual(self.sent[-1].color, "#00ff00")

    def test_a_color_of_your_own(self):
        self.settings(mic_mute_color="#2d9cff")
        self.ep.state["mic-a"] = True
        self.mm.poll()
        self.assertEqual(self.sent[-1].color, "#2d9cff")

    def test_only_during_a_call_applies_to_the_light_too(self):
        self.settings(mic_mute_call=True)
        self.ep.state["mic-a"] = True
        self.mm.poll(force=True)
        self.assertEqual(self.sent, [])


class Settings(Setup):
    def test_all_off_by_default(self):
        s = self.m.config["settings"]
        self.assertEqual((s["mic_mute_key"], s["mic_mute_light"], s["mic_mute_call"], s["mic_mute_color"]),
                         ("", "", False, ""))
        self.assertFalse(self.mm.wanted())
        self.assertEqual(self.mm.summary(), "off")

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        s = self.m.config["settings"]
        self.assertTrue(api.set_setting("mic_mute_key", "pause")["ok"])
        self.assertEqual(s["mic_mute_key"], "pause")
        self.assertFalse(api.set_setting("mic_mute_key", "f13")["ok"])
        self.assertEqual(s["mic_mute_key"], "pause")
        self.assertTrue(api.set_setting("mic_mute_call", 1)["ok"])
        self.assertIs(s["mic_mute_call"], True)
        self.assertTrue(api.set_setting("mic_mute_color", "#00ff64")["ok"])
        self.assertFalse(api.set_setting("mic_mute_color", "green")["ok"])
        self.assertEqual(s["mic_mute_color"], "#00ff64")
        self.assertTrue(api.set_setting("mic_mute_light", self.kb.id)["ok"])
        self.assertFalse(api.set_setting("mic_mute_light", "nothing:here")["ok"])
        self.assertEqual(s["mic_mute_light"], self.kb.id)
        self.assertTrue(api.set_setting("mic_mute_light", "")["ok"])

    def test_a_hand_edited_file_does_not_break_it(self):
        self.settings(mic_mute_key="nope", mic_mute_color="green")
        self.assertEqual(self.mm.key(), "")
        self.assertEqual(self.mm.color(), RED)

    def test_describe_says_what_it_knows(self):
        self.m._register(lk.Keyboard("wled:1", "wled", 30))
        d = self.mm.describe()
        self.assertEqual([k["id"] for k in d["keyboards"]], ["qmk:gx87"])
        self.assertIn("Scroll Lock", d["keyboards"][0]["keys"])
        self.assertEqual([k["id"] for k in d["keys"]], ["scroll", "pause", "esc", "caps", "num"])
        self.assertFalse(d["muted"])

    def test_the_report_names_it(self):
        self.settings(mic_mute_key="scroll", mic_mute_call=True)
        self.assertIn("Scroll Lock", self.mm.summary())
        self.assertIn("call", self.mm.summary())


class Watching(Setup):
    """The thread, with the fake Windows."""

    def wait_for(self, check, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not check():
            time.sleep(0.02)
        return check()

    def test_not_running_while_everything_is_off(self):
        self.mm.sync()
        self.assertFalse(self.mm.running())

    def test_it_starts_when_wanted_sees_the_mute_and_ends_when_not(self):
        self.settings(mic_mute_key="scroll")
        self.mm.sync()
        self.assertTrue(self.mm.running())
        self.ep.state["mic-a"] = True
        self.assertTrue(self.wait_for(lambda: self.mm.lit))
        self.settings(mic_mute_key="")
        self.mm.changed()
        self.assertTrue(self.wait_for(lambda: not self.mm.running()))
        self.assertFalse(self.mm.lit)

    def test_one_thread_however_often_it_is_asked(self):
        self.settings(mic_mute_key="scroll")
        for _ in range(5):
            self.mm.sync()
        self.assertEqual(sum(1 for t in __import__("threading").enumerate() if t.name == "micmute"), 1)

    def test_the_hotkey_mutes_and_shows_it_at_once(self):
        self.settings(mic_mute_key="scroll")
        self.assertIs(self.mm.pressed(), True)
        self.assertEqual(self.ep.sets, [("mic-a", True)])
        self.assertTrue(self.mm.lit)
        self.assertIs(self.mm.pressed(), False)
        self.assertFalse(self.mm.lit)

    def test_the_hotkey_works_with_no_display_switched_on(self):
        self.assertIs(self.mm.pressed(), True)
        self.assertEqual(self.ep.sets, [("mic-a", True)])
        self.assertFalse(self.mm.lit)

    def test_the_hotkey_without_a_microphone_changes_nothing(self):
        self.ep.broken = {"get", f"set{CONSOLE}"}
        self.settings(mic_mute_key="scroll")
        self.assertIsNone(self.mm.pressed())
        self.assertFalse(self.mm.lit)


if __name__ == "__main__":
    unittest.main()
