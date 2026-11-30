"""Your Glowstage keys lighting up while you hold the hotkey modifiers (hotkeyglow.py). Nothing here touches
real lights or Windows: the keyboards are recorders, GetAsyncKeyState is a fake, and the clock is the test's own."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import hotkeys
from glowstage.api import Api
from glowstage.colors import scale
from glowstage.config import Config
from glowstage.hotkeyglow import (HOLD, OTHER, POWER, PRESET, TIMER, HotkeyGlow, key_leds, kind_of, mods_text, plan,
                                  read_mods)
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk

LOOK = (10, 20, 30)
VK_CTRL, VK_ALT, VK_SHIFT, VK_LWIN = 0x11, 0x12, 0x10, 0x5B
ALL3 = {VK_CTRL, VK_ALT, VK_SHIFT}
NAMES = [f"Preset {n}" for n in range(1, 10)]


class Held:
    """A GetAsyncKeyState that says which keys are down (the high bit), and records what it was asked."""

    def __init__(self, *vks):
        self.down = set(vks)
        self.asked = []

    def __call__(self, vk):
        self.asked.append(vk)
        return -32768 if vk in self.down else 0       # (a signed short: 0x8000)


class Reading(unittest.TestCase):
    def test_the_modifiers_that_are_down(self):
        self.assertEqual(read_mods(Held(VK_CTRL, VK_ALT, VK_SHIFT)),
                         hotkeys.MOD_CONTROL | hotkeys.MOD_ALT | hotkeys.MOD_SHIFT)
        self.assertEqual(read_mods(Held(VK_CTRL)), hotkeys.MOD_CONTROL)
        self.assertEqual(read_mods(Held(VK_LWIN)), hotkeys.MOD_WIN)
        self.assertEqual(read_mods(Held()), 0)

    def test_only_the_toggle_bit_is_not_down(self):
        self.assertEqual(read_mods(lambda vk: 1), 0)       # (pressed and let go since the last look: not held now)

    def test_text(self):
        self.assertEqual(mods_text(hotkeys.MOD_CONTROL | hotkeys.MOD_ALT | hotkeys.MOD_SHIFT), "Ctrl+Alt+Shift")
        self.assertEqual(mods_text(hotkeys.MOD_CONTROL | hotkeys.MOD_WIN), "Ctrl+Win")


class WhichKeys(unittest.TestCase):
    def test_the_defaults(self):
        main, keys = plan({}, NAMES)
        self.assertEqual(mods_text(main), "Ctrl+Alt+Shift")
        self.assertEqual(set(keys), {"L", "S", "Up", "Down", "N", "Z", *"123456789"})

    def test_kinds(self):
        main, keys = plan({}, NAMES)
        self.assertEqual({keys[c] for c in "123456789"}, {"preset"})
        self.assertEqual((keys["L"], keys["Up"], keys["Down"]), ("power", "power", "power"))
        self.assertEqual(keys["N"], "timer")
        self.assertEqual((keys["S"], keys["Z"]), ("other", "other"))

    def test_kind_of(self):
        self.assertEqual(kind_of("preset:Cozy"), "preset")
        self.assertEqual(kind_of("next_preset"), "preset")
        self.assertEqual(kind_of("pc_power"), "power")
        self.assertEqual(kind_of("focus"), "timer")
        self.assertEqual(kind_of("breathe"), "timer")
        self.assertEqual(kind_of("mic_mute"), "other")

    def test_custom_keys(self):
        s = {"hotkey_keys": {"lights": "Ctrl+Alt+Shift+F13", "undo": "", "focus": "Ctrl+Alt+Shift+F",
                             "preset_1": "Ctrl+Alt+Q", "next_preset": "Ctrl+Alt+Shift+Right"}}
        main, keys = plan(s, NAMES)
        self.assertEqual(mods_text(main), "Ctrl+Alt+Shift")
        self.assertEqual(keys["F13"], "power")
        self.assertEqual(keys["F"], "timer")
        self.assertEqual(keys["Right"], "preset")
        self.assertNotIn("Z", keys)             # no key any more
        self.assertNotIn("1", keys)             # moved
        self.assertNotIn("Q", keys)             # other modifiers than the main ones: not lit with them

    def test_the_modifiers_most_keys_use_win(self):
        s = {"hotkey_keys": {a: f"Ctrl+Alt+{k}" for a, k in
                             [("lights", "L"), ("show", "S"), ("brighter", "Up"), ("darker", "Down"), ("sleep", "N")]}}
        main, keys = plan(s, NAMES)
        self.assertEqual(mods_text(main), "Ctrl+Alt+Shift")      # (the nine presets and undo still have three)
        s["hotkey_keys"].update({f"preset_{n}": f"Ctrl+Alt+{n}" for n in range(1, 10)} | {"undo": "Ctrl+Alt+Z"})
        main, keys = plan(s, NAMES)
        self.assertEqual(mods_text(main), "Ctrl+Alt")
        self.assertEqual(set(keys), {"L", "S", "Up", "Down", "N", "Z", *"123456789"})

    def test_a_preset_with_a_key_of_its_own(self):
        s = {"hotkey_keys": {"preset:Cozy": "Ctrl+Alt+Shift+C"}}
        main, keys = plan(s, NAMES + ["Cozy"])
        self.assertEqual(keys["C"], "preset")
        self.assertNotIn("C", plan(s, NAMES)[1])        # (a preset that is gone has no key)

    def test_no_keys_no_plan(self):
        s = {"hotkey_keys": {a: "" for a in hotkeys.DEFAULTS}}
        self.assertEqual(plan(s, NAMES), (0, {}))


class FindingThem(unittest.TestCase):
    def test_qmk_by_the_layout(self):
        kb = lk.qmk()
        found = key_leds(kb)
        for name in ("L", "S", "N", "Z", "Up", "Down", "1", "9", "F5"):
            self.assertIn(name, found)
        self.assertEqual(len(set(found.values())), len(found))
        xs = [kb.fixture["geometry"][found[c]][0] for c in "ASD"]
        self.assertEqual(xs, sorted(xs))

    def test_openrgb_by_name(self):
        kb = lk.openrgb(["Key: Escape", "Key: L", "Key: Up Arrow", "Key: 1", "Key: Page Down", "Key: Number Pad 1"])
        self.assertEqual(key_leds(kb), {"L": 1, "Up": 2, "1": 3, "PageDown": 4, "Num1": 5})

    def test_razer_grid(self):
        found = key_leds(lk.razer())
        self.assertEqual(found["1"], 1 * 0 + (2 + 0) * 6 + 1)       # row 1, column 2
        self.assertEqual(found["L"], 10 * 6 + 3)
        self.assertEqual(found["Up"], 16 * 6 + 4)
        self.assertEqual(found["F1"], 3 * 6)

    def test_what_is_no_keyboard_gets_nothing(self):
        self.assertEqual(key_leds(lk.Keyboard("wled:1", "wled", 60)), {})
        self.assertEqual(key_leds(lk.razer(type_id="mouse", rows=9, cols=9)), {})


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now = 1000.0
        self.keys = Held()
        self.hg = self.m.hotkeyglow = HotkeyGlow(self.m, get_state=self.keys, clock=lambda: self.now)
        self.kb = lk.qmk()
        self.m._register(self.kb)

    def tearDown(self):
        self.hg.stop()
        self.m.volume.stop()
        self.m.timerkeys.stop()
        self.m.micmute.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def on(self):
        self.settings(hotkey_keys_glow=True, hotkeys=True)

    def hold(self, *vks, wait=HOLD):
        """Press these (and nothing else), look, and keep holding for `wait` seconds."""
        self.keys.down = set(vks)
        self.hg.poll()
        self.now += wait
        self.hg.poll()

    def stream(self, brightness=100):
        self.kb.streaming = True
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                          "brightness": brightness})
        from glowstage.effects import EFFECTS
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [LOOK] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return self.kb.frames[-1]

    def at(self, name):
        return key_leds(self.kb)[name]


class TheSetting(Setup):
    def test_off_by_default(self):
        s = Config(Path(self.tmp.name) / "fresh.json")["settings"]
        self.assertIs(s["hotkey_keys_glow"], False)

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m, hotkeys=SimpleNamespace(set_enabled=lambda on: None)))
        self.assertTrue(api.set_setting("hotkey_keys_glow", True)["ok"])
        self.assertIs(self.m.config["settings"]["hotkey_keys_glow"], True)
        self.assertTrue(api.set_setting("hotkey_keys_glow", 0)["ok"])
        self.assertIs(self.m.config["settings"]["hotkey_keys_glow"], False)

    def test_describe_names_the_modifiers_and_the_report_says_what_it_does(self):
        self.assertEqual(self.hg.summary(), "off")
        self.settings(hotkey_keys_glow=True)
        self.assertEqual(self.hg.summary(), "on (hotkeys are off)")
        self.on()
        d = self.hg.describe()
        self.assertEqual((d["on"], d["mods"]), (True, "Ctrl+Alt+Shift"))
        self.assertEqual([k["id"] for k in d["keyboards"]], ["qmk:gx87"])
        self.assertIn("qmk:gx87", self.hg.summary())

    def test_describe_follows_the_keys_you_chose(self):
        self.on()
        self.settings(hotkey_keys={a: "Ctrl+Alt+" + k for a, k in
                                   [("lights", "L"), ("show", "S"), ("brighter", "Up"), ("darker", "Down"), ("sleep", "N"),
                                    ("undo", "Z")] + [(f"preset_{n}", str(n)) for n in range(1, 10)]})
        self.assertEqual(self.hg.describe()["mods"], "Ctrl+Alt")


class HoldingThem(Setup):
    def setUp(self):
        super().setUp()
        self.on()

    def test_nothing_held_nothing_lit(self):
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_held_long_enough_the_keys_light_up_in_their_kind_colors(self):
        self.hold(*ALL3)
        frame = self.stream()
        want = {"L": POWER, "Up": POWER, "Down": POWER, "N": TIMER, "S": OTHER, "Z": OTHER, **{c: PRESET for c in "123456789"}}
        for name, color in want.items():
            self.assertEqual(frame[self.at(name)], color, name)

    def test_only_those_keys_and_nothing_else(self):
        self.hold(*ALL3)
        frame = self.stream()
        lit = {self.at(n) for n in ("L", "S", "N", "Z", "Up", "Down", *"123456789")}
        self.assertEqual({c for i, c in enumerate(frame) if i not in lit}, {LOOK})

    def test_the_hold_delay(self):
        self.keys.down = set(ALL3)
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.now += HOLD - 0.05
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))        # (a normal Ctrl+Shift+T is over by now)
        self.now += 0.06
        self.hg.poll()
        self.assertIsNotNone(self.hg.overlay(self.kb, 100))

    def test_a_shortcut_that_is_let_go_in_time_never_shows(self):
        self.hold(*ALL3, wait=0.3)
        self.keys.down = set()
        self.hg.poll()
        self.now += 1
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))

    def test_letting_go_clears_at_once(self):
        self.hold(*ALL3)
        self.assertIsNotNone(self.hg.overlay(self.kb, 100))
        self.keys.down = set()
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_letting_go_of_one_modifier_clears_and_the_count_starts_again(self):
        self.hold(*ALL3)
        self.keys.down = {VK_CTRL, VK_ALT}
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.keys.down = set(ALL3)
        self.hg.poll()
        self.assertIsNone(self.hg.overlay(self.kb, 100))        # (not at once: half a second again)
        self.now += HOLD
        self.hg.poll()
        self.assertIsNotNone(self.hg.overlay(self.kb, 100))

    def test_another_modifier_too_is_not_the_combination(self):
        self.hold(*ALL3, VK_LWIN)
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.hold(VK_CTRL)
        self.assertIsNone(self.hg.overlay(self.kb, 100))

    def test_it_follows_the_modifiers_of_your_keys(self):
        self.settings(hotkey_keys={a: "Win+Alt+" + k for a, k in
                                   [("lights", "L"), ("show", "S"), ("brighter", "Up"), ("darker", "Down"), ("sleep", "N"),
                                    ("undo", "Z")] + [(f"preset_{n}", str(n)) for n in range(1, 10)]})
        self.hold(*ALL3)
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.hold(VK_LWIN, VK_ALT)
        self.assertEqual(self.stream()[self.at("L")], POWER)

    def test_at_the_brightness_of_the_light(self):
        self.hold(*ALL3)
        self.assertEqual(self.stream(brightness=50)[self.at("1")], scale(PRESET, 0.5))

    def test_a_key_you_cleared_does_not_light(self):
        self.settings(hotkey_keys={"undo": ""})
        self.hold(*ALL3)
        self.assertEqual(self.stream()[self.at("Z")], LOOK)

    def test_it_goes_on_top_of_the_other_overlays(self):
        self.m.micmute.overlay = lambda dev, level: {self.at("L"): (255, 0, 0)}
        self.hold(*ALL3)
        self.assertEqual(self.stream()[self.at("L")], POWER)
        self.keys.down = set()
        self.hg.poll()
        self.assertEqual(self.stream()[self.at("L")], (255, 0, 0))          # ... and the mute is back when you let go


class OnlyWhileWanted(Setup):
    def test_off_it_never_asks_windows(self):
        self.settings(hotkeys=True)
        self.hold(*ALL3)
        self.assertEqual(self.keys.asked, [])
        self.assertIsNone(self.hg.overlay(self.kb, 100))

    def test_hotkeys_off_nothing_lights(self):
        self.settings(hotkey_keys_glow=True)
        self.hold(*ALL3)
        self.assertEqual(self.keys.asked, [])
        self.assertIsNone(self.hg.overlay(self.kb, 100))
        self.assertFalse(self.hg.wanted())

    def test_switching_it_off_while_held_lets_the_keys_go(self):
        self.on()
        self.hold(*ALL3)
        self.assertIsNotNone(self.hg.overlay(self.kb, 100))
        self.settings(hotkey_keys_glow=False)
        self.assertIsNone(self.hg.overlay(self.kb, 100))            # (at once, before the next look)
        self.hg.poll()
        self.assertEqual(set(self.stream()), {LOOK})

    def test_switching_the_hotkeys_off_while_held_lets_the_keys_go(self):
        self.on()
        self.hold(*ALL3)
        self.settings(hotkeys=False)
        self.hg.changed()
        self.assertIsNone(self.hg.overlay(self.kb, 100))

    def test_no_keyboard_nothing_runs(self):
        self.on()
        del self.m.devices[self.kb.id]
        self.assertFalse(self.hg.wanted())
        self.hg.sync()
        self.assertFalse(self.hg.running())
        self.m._register(lk.Keyboard("wled:1", "wled", 60))
        self.assertFalse(self.hg.wanted())

    def test_the_watcher_runs_while_wanted_and_stops_when_not(self):
        self.on()
        self.assertTrue(self.hg.wanted())
        self.hg.sync()
        self.assertTrue(self.hg.running())
        self.settings(hotkey_keys_glow=False)
        deadline = time.monotonic() + 4
        while self.hg.running() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(self.hg.running())

    def test_only_modifiers_are_asked_for(self):
        self.on()
        self.hold(*ALL3)
        self.assertLessEqual(set(self.keys.asked), {0x10, 0x11, 0x12, 0x5B, 0x5C})


class OtherLights(Setup):
    def test_other_lights_get_nothing(self):
        self.on()
        other = lk.Keyboard("wled:1", "wled", 60)
        mouse = lk.razer(type_id="mouse", rows=9, cols=9)
        for dev in (other, mouse):
            self.m._register(dev)
        self.hold(*ALL3)
        self.assertIsNone(self.hg.overlay(other, 100))
        self.assertIsNone(self.hg.overlay(mouse, 100))
        self.assertIsNotNone(self.hg.overlay(self.kb, 100))
        self.assertEqual([d.id for d in self.hg.keyboards()], [self.kb.id])

    def test_the_other_keyboard_overlay_still_works_when_this_one_is_not_held(self):
        self.on()
        self.hg.poll()
        self.assertEqual(self.m.overlay(self.kb, 100), None)


class APlainColor(Setup):
    def setUp(self):
        super().setUp()
        self.on()
        self.sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff"})

    def test_sent_again_when_the_keys_come_and_when_they_go(self):
        self.keys.down = set(ALL3)
        self.hg.poll()
        self.assertEqual(len(self.sent), 0)                 # (not yet: half a second)
        self.now += HOLD
        self.hg.poll()
        self.assertEqual(len(self.sent), 1)
        self.now += 2
        self.hg.poll()
        self.assertEqual(len(self.sent), 1)                 # (nothing changed: no need)
        self.keys.down = set()
        self.hg.poll()
        self.assertEqual(len(self.sent), 2)

    def test_the_plain_frame_has_the_keys(self):
        self.hold(*ALL3)
        sent = []
        self.kb.send_frame = lambda colors: sent.append(list(colors))
        self.kb.show_plain((0, 0, 255), self.m.states[self.kb.id])
        self.assertEqual(sent[-1][self.at("L")], POWER)
        self.assertEqual(sent[-1][0], (0, 0, 255))

    def test_not_a_keyboard_glowstage_hasnt_driven_or_one_that_is_off(self):
        self.m._applied.discard(self.kb.id)
        self.hold(*ALL3)
        self.assertEqual(self.sent, [])
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": False, "mode": "color", "color": "#0000ff"})
        self.keys.down = set()
        self.hg.poll()
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
