"""The key overlays together (manager.overlay): game keys, lock keys, the volume, the timers, the muted
microphone and the hotkey keys on one keyboard at once. Each is tested alone in its own file; these are
the places where they meet. Windows is always a fake; no real key is read, no real volume or microphone
is touched, and the lights' workers are stand-ins that record what they are handed."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import hotkeyglow, lockkeys
from glowstage.config import Config
from glowstage.effects import EFFECTS
from glowstage.hotkeyglow import COLORS
from glowstage.lockkeys import find_leds
from glowstage.manager import DeviceManager
from glowstage.micmute import RED
from glowstage.state import LightState
from glowstage.timerkeys import WORK
from glowstage import gamekeys, micmute, timerkeys, volume
from tests import test_lock_keys as lk

LOOK = (10, 20, 30)


class Together(unittest.TestCase):
    """One manager, one QMK keyboard (the GX87), every overlay switched on and its fakes in place."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.kb = lk.qmk()
        self.m._register(self.kb)
        self.sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append((st, instant)))
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00"})
        self.m.config["settings"].update(lock_keys=True, volume_keys=True, timer_keys=True, game_keys=True,
                                         hotkey_keys_glow=True, hotkeys=True)
        self.m.volume.speakers = SimpleNamespace(read=lambda: (0.5, False))

    def tearDown(self):
        for part in (self.m.locks, self.m.micmute, self.m.volume, self.m.timerkeys, self.m.hotkeyglow, self.m.gamekeys):
            part.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def effect_frame(self, dev=None, brightness=100):
        """One frame of the engine on this light, the look drawing LOOK everywhere."""
        dev = dev or self.kb
        dev.streaming = True
        self.m.states[dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                      "brightness": brightness})
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [LOOK] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return dev.frames[-1]


class Painted(Together):
    """The microphone's light is the keyboard itself: it shows red as a plain color of its own (micmute._send)
    while the microphone is muted, and the other overlays send a light its state again when their keys change."""

    def setUp(self):
        super().setUp()
        self.settings(mic_mute_light=self.kb.id)
        self.m.micmute.mic = SimpleNamespace(muted=lambda: True)     # (a microphone that is muted; Windows is not asked)
        self.m.micmute._show(True)                    # (muted: the keyboard is sent red)
        self.assertEqual(self.m.micmute.painted, self.kb.id)
        self.assertEqual(self.sent[-1][0].color, "#ff0000")
        self.sent.clear()

    def test_a_lock_key_does_not_give_the_keyboard_its_own_color_back_while_it_shows_the_mute(self):
        self.m.locks._get = lk.keys_down("caps")
        self.m.locks.poll()
        self.assertTrue(self.sent)
        self.assertTrue(all(st.color == "#ff0000" for st, _ in self.sent), [st.color for st, _ in self.sent])

    def test_nor_do_the_volume_a_timer_the_game_or_the_hotkeys(self):
        self.m.volume._show((0.3, False))
        self.m.gamekeys._on = True
        self.m.gamekeys.reapply()
        self.m.hotkeyglow.reapply()
        self.m.timerkeys.reapply()
        self.assertGreaterEqual(len(self.sent), 4)
        self.assertTrue(all(st.color == "#ff0000" for st, _ in self.sent), [st.color for st, _ in self.sent])

    def test_the_mute_asked_again_keeps_the_light_red(self):
        """A setting changes while it is muted and shown: micmute sends the keyboards their color again and
        must not leave it at that."""
        self.m.micmute.poll(force=True)
        self.assertTrue(self.sent)
        self.assertEqual(self.sent[-1][0].color, "#ff0000")

    def test_the_keys_still_show_on_the_red_keyboard(self):
        """It is a plain color, so the keys go on top of it, and on a keyboard whose own look is an effect too."""
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.m.locks._get = lk.keys_down("caps")
        self.m.locks.poll()
        self.assertTrue(self.sent)
        self.assertEqual(self.sent[-1][0].mode, "color")
        self.assertEqual(self.sent[-1][0].color, "#ff0000")

    def test_unmuted_the_keyboard_gets_its_own_state_again(self):
        self.m.micmute._show(False)
        self.assertEqual(self.sent[-1][0].color, "#00ff00")
        self.assertIsNone(self.m.micmute.painted)

    def test_a_painted_keyboard_that_comes_back_online_is_painted_again(self):
        self.kb.online = False
        self.sent.clear()
        self.kb.online = True
        self.m._came_online(self.kb)
        self.assertEqual(self.sent[-1][0].color, "#ff0000")


class AllAtOnce(Together):
    """Caps Lock on, a focus timer running, the volume changing, a game on, the microphone muted (on Esc) and
    Ctrl+Alt+Shift held, all at the same moment."""

    def setUp(self):
        super().setUp()
        m = self.m
        self.settings(mic_mute_key="esc")
        m.locks._on = frozenset({"caps"})
        m.volume.level, m.volume.muted, m.volume.until = 0.5, False, time.monotonic() + 60
        m.focus.phase, m.focus.work, m.focus.at = "work", 25, time.time() + 25 * 60
        m.gamekeys._on = True
        m.micmute.lit = True
        m.hotkeyglow._lit = {"1": "preset", "F2": "timer", "L": "power"}
        self.caps = find_leds(self.kb)["caps"]
        self.game = gamekeys.key_leds(self.kb)
        self.esc = micmute.key_leds(self.kb)["esc"]
        self.hot = hotkeyglow.key_leds(self.kb)
        self.number = volume.row_leds(self.kb)
        self.fkeys = timerkeys.row_leds(self.kb)

    def check(self, paint, f=1.0):
        lit = lambda c: tuple(round(v * f) for v in c)
        self.assertEqual(paint[self.caps], lit(lockkeys.WHITE))
        self.assertEqual(paint[self.esc], lit(RED))
        for k in "WASD":
            self.assertEqual(paint[self.game[k]], lit(gamekeys.WARM), k)
        self.assertEqual(paint[self.hot["1"]], lit(COLORS["preset"]))    # (the hotkey beats the volume and the game)
        self.assertEqual(paint[self.hot["F2"]], lit(COLORS["timer"]))    # (and the timer)
        self.assertEqual(paint[self.hot["L"]], lit(COLORS["power"]))
        self.assertEqual(paint[self.number[1]], lit(volume.scale(volume.WHITE, 1.0)))   # (the volume: half filled, so "2" is full)
        self.assertEqual(paint[self.fkeys[0]], lit(WORK))                # (the timer: F1 is full at the start)

    def test_each_one_wins_where_it_should_and_the_others_still_show(self):
        self.check(self.m.overlay(self.kb, 100))

    def test_it_is_the_same_every_frame(self):
        first = self.m.overlay(self.kb, 100)
        for _ in range(5):
            self.assertEqual(self.m.overlay(self.kb, 100), first)

    def test_the_night_limit_holds_for_all_of_them(self):
        self.check(self.m.overlay(self.kb, 40), 0.4)

    def test_on_an_effect_the_frame_has_them_and_the_look_everywhere_else(self):
        frame = self.effect_frame()
        paint = self.m.overlay(self.kb, 100)
        for i, c in enumerate(frame):
            self.assertEqual(c, paint.get(i, LOOK), i)

    def test_on_a_plain_color_one_frame_has_them_and_the_color_everywhere_else(self):
        self.kb.apply(LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00"}))
        paint = self.m.overlay(self.kb, 100)
        for i, c in enumerate(self.kb.frames[-1]):
            self.assertEqual(c, paint.get(i, (0, 255, 0)), i)

    def test_when_one_ends_the_keys_under_it_come_back(self):
        m = self.m
        m.hotkeyglow._lit = {}
        self.assertEqual(m.overlay(self.kb, 100)[self.number[0]], volume.scale(volume.WHITE, 1.0))
        m.volume.until = 0.0
        paint = m.overlay(self.kb, 100)
        self.assertNotIn(self.number[0], paint)
        self.assertEqual(paint[self.game["W"]], gamekeys.WARM)
        self.assertEqual(paint[self.caps], lockkeys.WHITE)
        m.gamekeys._on = False
        self.assertNotIn(self.game["W"], m.overlay(self.kb, 100))


class RazerGrid(Together):
    """Razer through Synapse: Chroma's 6 x 22 grid, pixels column by column. The modules each carry the spots
    of their keys; one key must be one spot in all of them."""

    def spots(self):
        """(module, key, vk, (row, column)) of every key any module places on the grid."""
        out = [("lockkeys", n, lockkeys.VK[n], s) for n, s in lockkeys.RAZER_KEYS.items()]
        for mod in (micmute, gamekeys, hotkeyglow, volume, timerkeys):
            out += [(mod.__name__, k, mod.VKS[k], s) for k, s in mod.SPOTS.items() if k in mod.VKS]
        return out

    def test_every_module_puts_a_key_where_the_painted_keyboard_has_it(self):
        from glowstage import paintkeys
        place = {vk: rc for rc, vk in paintkeys.RAZER_KEYS.items()}
        wrong = [(mod, key, spot, place[vk]) for mod, key, vk, spot in self.spots() if vk in place and place[vk] != spot]
        self.assertEqual(wrong, [])

    def test_the_grid_has_22_columns_and_the_number_pad_is_the_last_four(self):
        """So Num Lock, the first key of the pad, is in column 18; the keys next to Print Screen share its columns."""
        dev = lk.razer()
        self.assertEqual(find_leds(dev)["num"], 18 * 6 + 1)
        self.assertEqual(micmute.key_leds(dev)["num"], 18 * 6 + 1)
        self.assertEqual(hotkeyglow.key_leds(dev)["Insert"] // 6, lockkeys.RAZER_KEYS["scroll"][1] - 1)
        for mod, key, vk, (row, col) in self.spots():
            self.assertLess(col * 6 + row, dev.pixel_count, (mod, key))

    def test_no_two_keys_of_one_module_share_a_spot(self):
        for mod in (micmute, gamekeys, hotkeyglow):
            spots = list(mod.SPOTS.values())
            self.assertEqual(len(spots), len(set(spots)), mod.__name__)


class HotkeyWatcher(Together):
    def test_it_does_not_work_out_its_keys_fifteen_times_a_second_while_nothing_is_held(self):
        hk = self.m.hotkeyglow
        hk._get = lambda vk: 0
        with mock.patch.object(hotkeyglow, "plan", wraps=hotkeyglow.plan) as plan:
            for i in range(30):
                hk.poll(now=i / 15)
        self.assertEqual(plan.call_count, 0)

    def test_but_it_does_when_the_modifiers_are_held(self):
        hk = self.m.hotkeyglow
        down = {hotkeyglow.VK_CONTROL, hotkeyglow.VK_MENU, hotkeyglow.VK_SHIFT}
        hk._get = lambda vk: 0x8000 if vk in down else 0
        hk.poll(now=0.0)
        hk.poll(now=1.0)
        self.assertTrue(hk._lit)


if __name__ == "__main__":
    unittest.main()
