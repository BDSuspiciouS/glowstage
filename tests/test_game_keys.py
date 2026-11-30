"""The keys you play with, lit while a game is on (gamekeys.py). Nothing here touches real lights, Windows or a game:
the keyboards are recorders, "a game is on" is a fake the test controls, and the clock is the test's own."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import automations
from glowstage.api import Api
from glowstage.colors import scale
from glowstage.config import Config
from glowstage.gamekeys import (BASE, MORE, OFF_AFTER, ON_CONNECTED, ON_SCREEN, WARM, GameKeys, clean_more, key_leds)
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk

LOOK = (10, 20, 30)
RED = (255, 0, 0)


class Playing:
    """What says a game is on: "" (none), "cs2", "game" (full screen) ..."""

    def __init__(self):
        self.kind = ""
        self.asked = 0

    def __call__(self, now):
        self.asked += 1
        return self.kind


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now = 1000.0
        self.game = Playing()
        self.gk = self.m.gamekeys = GameKeys(self.m, source=self.game, clock=lambda: self.now)
        self.kb = lk.qmk()
        self.m._register(self.kb)

    def tearDown(self):
        self.gk.stop()
        self.m.volume.stop()
        self.m.timerkeys.stop()
        self.m.micmute.stop()
        self.m.locks.stop()
        self.m.hotkeyglow.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def on(self, **kw):
        self.settings(game_keys=True, **kw)

    def play(self, kind="cs2", wait=ON_SCREEN):
        """A game starts, is looked at, and has been on for `wait` seconds."""
        self.game.kind = kind
        self.gk.poll()
        self.now += wait
        self.gk.poll()

    def stream(self, dev=None, brightness=100, **state):
        dev = dev or self.kb
        dev.streaming = True
        self.m.states[dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                      "brightness": brightness, **state})
        from glowstage.effects import EFFECTS
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [LOOK] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return dev.frames[-1]

    def at(self, name, dev=None):
        return key_leds(dev or self.kb)[name]


class TheSetting(Setup):
    def test_off_by_default(self):
        s = Config(Path(self.tmp.name) / "fresh.json")["settings"]
        self.assertEqual((s["game_keys"], s["game_keys_more"], s["game_keys_color"]), (False, [], ""))
        self.assertEqual(self.gk.summary(), "off")
        self.assertFalse(self.gk.wanted())

    def test_off_a_game_lights_nothing_and_nobody_asks(self):
        self.game.kind = "cs2"
        self.gk.poll()
        self.now += 10
        self.gk.poll()
        self.assertEqual(self.game.asked, 0)
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m, hotkeys=SimpleNamespace(set_enabled=lambda on: None)))
        self.assertTrue(api.set_setting("game_keys", True)["ok"])
        self.assertIs(self.m.config["settings"]["game_keys"], True)
        self.assertTrue(api.set_setting("game_keys_more", ["arrows", "bogus", "space", 7])["ok"])
        self.assertEqual(self.m.config["settings"]["game_keys_more"], ["space", "arrows"])
        self.assertTrue(api.set_setting("game_keys_color", "#00FF64")["ok"])
        self.assertEqual(self.m.config["settings"]["game_keys_color"], "#00ff64")
        self.assertFalse(api.set_setting("game_keys_color", "green")["ok"])
        self.assertTrue(api.set_setting("game_keys", 0)["ok"])
        self.assertIs(self.m.config["settings"]["game_keys"], False)

    def test_describe_and_the_report(self):
        self.on(game_keys_more=["space"])
        d = self.gk.describe()
        self.assertEqual((d["on"], d["more"], d["color"], d["shown"]), (True, ["space"], "", False))
        self.assertEqual([k["id"] for k in d["keyboards"]], ["qmk:gx87"])
        self.assertIn("qmk:gx87", self.gk.summary())
        self.play()
        self.assertTrue(self.gk.describe()["shown"])


class WhichKeys(unittest.TestCase):
    def test_clean_more(self):
        self.assertEqual(clean_more(["arrows", "x", "space", "space"]), ["space", "arrows"])
        for odd in (None, "space", 5, {"space": 1}, [[]]):
            self.assertEqual(clean_more(odd), [])

    def test_the_keys_are_found_on_every_kind_of_keyboard(self):
        every = [k for _, keys in MORE.values() for k in keys]
        qmk = key_leds(lk.qmk())
        self.assertTrue(set(BASE) <= set(qmk))
        self.assertLessEqual(len(set(qmk.values())), len(qmk))
        razer = key_leds(lk.razer())
        self.assertEqual(set(razer), set(BASE) | set(every))
        self.assertEqual(razer["W"], (2 + 1) * 6 + 2)          # row 2, column 3
        self.assertEqual(razer["LShift"], 1 * 6 + 4)
        self.assertEqual(razer["Space"], 7 * 6 + 5)
        names = ["Key: W", "Key: A", "Key: S", "Key: D", "Key: Space", "Key: Left Shift", "Key: Left Control", "Key: Up Arrow"]
        found = key_leds(lk.openrgb(names))
        self.assertEqual(found, {"W": 0, "A": 1, "S": 2, "D": 3, "Space": 4, "LShift": 5, "LCtrl": 6, "Up": 7})

    def test_a_board_without_wasd_is_no_board_to_play_on(self):
        self.assertEqual(key_leds(lk.openrgb(["Key: Escape", "Key: W"])), {})

    def test_what_is_no_keyboard_gets_nothing(self):
        self.assertEqual(key_leds(lk.Keyboard("wled:1", "wled", 60)), {})
        self.assertEqual(key_leds(lk.razer(type_id="mouse", rows=9, cols=9)), {})


class WhilePlaying(Setup):
    def setUp(self):
        super().setUp()
        self.on()

    def test_wasd_and_nothing_else_glow_on_top_of_the_look(self):
        self.play()
        frame = self.stream()
        lit = {self.at(k) for k in BASE}
        for k in BASE:
            self.assertEqual(frame[self.at(k)], WARM)
        self.assertEqual({c for i, c in enumerate(frame) if i not in lit}, {LOOK})

    def test_no_game_no_keys(self):
        self.gk.poll()
        self.now += 60
        self.gk.poll()
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_a_connected_game_shows_after_a_moment_a_full_screen_one_after_a_few_seconds(self):
        self.game.kind = "cs2"
        self.gk.poll()
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.now += ON_CONNECTED
        self.gk.poll()
        self.assertIsNotNone(self.gk.overlay(self.kb, 100))
        self.gk.stop()
        self.game.kind = ""
        self.gk.poll()
        self.now += OFF_AFTER
        self.gk.poll()
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.game.kind = "game"
        self.gk.poll()
        self.now += ON_SCREEN - 0.1
        self.gk.poll()
        self.assertIsNone(self.gk.overlay(self.kb, 100))        # (alt-tabbing through a game)
        self.now += 0.2
        self.gk.poll()
        self.assertIsNotNone(self.gk.overlay(self.kb, 100))

    def test_it_ends_a_few_seconds_after_the_game_is_gone(self):
        self.play()
        self.game.kind = ""
        self.gk.poll()
        self.now += OFF_AFTER - 0.5
        self.gk.poll()
        self.assertIsNotNone(self.gk.overlay(self.kb, 100))        # (a pause or a loading screen)
        self.now += 0.6
        self.gk.poll()
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_a_game_that_comes_back_in_time_keeps_the_keys(self):
        self.play()
        self.game.kind = ""
        self.gk.poll()
        self.now += OFF_AFTER - 1
        self.gk.poll()
        self.game.kind = "cs2"
        self.gk.poll()
        self.now += OFF_AFTER
        self.gk.poll()
        self.assertIsNotNone(self.gk.overlay(self.kb, 100))

    def test_switching_it_off_while_playing_lets_the_keys_go_at_once(self):
        self.play()
        self.settings(game_keys=False)
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.gk.changed()
        self.assertFalse(self.gk.describe()["shown"])
        self.settings(game_keys=True)
        self.assertIsNone(self.gk.overlay(self.kb, 100))        # (it starts again from nothing)

    def test_your_color(self):
        self.settings(game_keys_color="#00ff64")
        self.play()
        self.assertEqual(self.stream()[self.at("W")], (0, 255, 100))

    def test_more_keys(self):
        self.settings(game_keys_more=["space", "arrows", "numbers"])
        self.play()
        frame = self.stream(dev=self.kb)
        for k in (*BASE, "Space", "Up", "Down", "Left", "Right", "1", "5"):
            self.assertEqual(frame[self.at(k)], WARM, k)
        self.assertEqual(frame[self.at("Q")], LOOK)
        self.assertEqual(frame[self.at("6")] if "6" in key_leds(self.kb) else LOOK, LOOK)

    def test_every_group_lights_its_keys_on_a_razer_keyboard(self):
        dev = lk.razer()
        self.m._register(dev)
        self.settings(game_keys_more=list(MORE))
        self.play()
        frame = self.stream(dev)
        want = {k for _, keys in MORE.values() for k in keys} | set(BASE)
        self.assertEqual({i for i, c in enumerate(frame) if c == WARM}, {key_leds(dev)[k] for k in want})

    def test_the_game_asked_is_automations_playing(self):
        """The default source is the automatic looks' own check, which works with no automatic look switched on."""
        gk = GameKeys(self.m, clock=lambda: self.now)
        self.settings(auto_game="", auto_video="")
        with mock.patch.object(self.m.automations, "playing", return_value="lol") as playing:
            gk.poll()
            self.now += 2
            gk.poll()
        self.assertTrue(playing.called)
        self.assertTrue(gk.describe()["shown"])


class AtTheBrightnessOfTheLight(Setup):
    def setUp(self):
        super().setUp()
        self.on()
        self.play()

    def test_at_the_brightness_of_the_light(self):
        self.assertEqual(self.stream(brightness=50)[self.at("W")], scale(WARM, 0.5))

    def test_the_night_limit_holds_for_the_keys_too(self):
        self.kb.cap = 20
        self.assertEqual(self.stream(brightness=100)[self.at("W")], scale(WARM, 0.2))

    def test_the_balance_holds(self):
        self.kb.set_balance(warmth=50)
        self.assertEqual(self.stream()[self.at("W")], self.kb.balanced(WARM))


class LeftAlone(Setup):
    def setUp(self):
        super().setUp()
        self.on()
        self.play()

    def test_a_locked_light_gets_nothing(self):
        self.m.config.data["locked"] = [self.kb.id]
        self.assertIsNone(self.gk.overlay(self.kb, 100))
        self.assertEqual(set(self.stream()), {LOOK})

    def test_a_light_that_is_off_gets_nothing(self):
        self.m.states[self.kb.id] = LightState.from_dict({"on": False})
        self.assertIsNone(self.gk.overlay(self.kb, 100))

    def test_other_lights_get_nothing(self):
        strip = lk.Keyboard("wled:1", "wled", 8)
        mouse = lk.razer(type_id="mouse", rows=9, cols=9)
        for dev in (strip, mouse):
            self.m._register(dev)
        self.assertIsNone(self.gk.overlay(strip, 100))
        self.assertIsNone(self.gk.overlay(mouse, 100))
        self.assertEqual(set(self.stream(strip)), {LOOK})
        self.assertEqual([d.id for d in self.gk.keyboards()], [self.kb.id])

    def test_the_other_keyboard_is_drawn_and_the_strip_is_not(self):
        second = lk.qmk("qmk:other")
        self.m._register(second)
        self.assertEqual(self.stream(second)[self.at("W", second)], WARM)


class OnAPlainColor(Setup):
    def setUp(self):
        super().setUp()
        self.on()
        self.state = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000", "brightness": 50})

    def test_without_a_game_it_is_the_plain_color_as_always(self):
        self.kb.apply(self.state)
        self.assertEqual(self.kb.colors, [((255, 0, 0), 50)])
        self.assertEqual(self.kb.frames, [])

    def test_in_a_game_one_frame_with_the_keys(self):
        self.play()
        self.kb.apply(self.state)
        self.assertEqual(self.kb.colors, [])
        frame = self.kb.frames[-1]
        lit = {self.at(k) for k in BASE}
        self.assertTrue(all(frame[i] == scale(WARM, 0.5) for i in lit))
        self.assertEqual({c for i, c in enumerate(frame) if i not in lit}, {(128, 0, 0)})

    def test_the_night_limit_and_the_balance_hold(self):
        self.play()
        self.kb.cap = 20
        self.kb.set_balance(warmth=50)
        self.kb.apply(self.state)
        frame = self.kb.frames[-1]
        self.assertEqual(frame[self.at("W")], self.kb.balanced(scale(WARM, 0.2)))

    def test_a_light_that_is_off_shows_nothing(self):
        self.play()
        self.kb.apply(self.state.patched({"on": False}))
        self.assertEqual(self.kb.frames, [])

    def test_the_keys_coming_and_going_send_the_color_again(self):
        self.m.states[self.kb.id] = self.state
        sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: sent.append(instant))
        self.m._applied.add(self.kb.id)
        self.play()
        self.assertEqual(sent, [True])
        self.game.kind = ""
        self.gk.poll()
        self.now += OFF_AFTER
        self.gk.poll()
        self.assertEqual(sent, [True, True])

    def test_a_locked_light_is_not_sent_anything(self):
        self.m.states[self.kb.id] = self.state
        sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: sent.append(instant))
        self.m._applied.add(self.kb.id)
        self.m.config.data["locked"] = [self.kb.id]
        self.play()
        self.assertEqual(sent, [])


class WhoWins(Setup):
    """The game keys sit under every other overlay on a key they share."""

    def setUp(self):
        super().setUp()
        self.on()
        self.play()

    def test_a_lock_key(self):
        self.settings(lock_keys=True)
        self.m.locks._on = frozenset({"caps"})
        caps = lk.find_leds(self.kb)["caps"]
        # (Caps Lock isn't a game key: both show)
        frame = self.stream()
        self.assertEqual(frame[caps], (255, 255, 255))
        self.assertEqual(frame[self.at("W")], WARM)

    def test_the_muted_microphone_wins_on_a_shared_key(self):
        self.m.micmute.overlay = lambda dev, level: {self.at("W"): RED}
        self.assertEqual(self.stream()[self.at("W")], RED)
        self.assertEqual(self.stream()[self.at("A")], WARM)

    def test_a_lock_the_volume_a_timer_and_the_hotkey_keys_win_too(self):
        for name in ("locks", "volume", "timerkeys", "hotkeyglow"):
            with self.subTest(name):
                part = getattr(self.m, name)
                real = part.overlay
                part.overlay = lambda dev, level: {self.at("S"): RED}
                try:
                    self.assertEqual(self.stream()[self.at("S")], RED)
                finally:
                    part.overlay = real

    def test_when_the_other_one_ends_the_game_key_is_back(self):
        real = self.m.micmute.overlay
        self.m.micmute.overlay = lambda dev, level: {self.at("W"): RED}
        self.assertEqual(self.stream()[self.at("W")], RED)
        self.m.micmute.overlay = real
        self.assertEqual(self.stream()[self.at("W")], WARM)


class OddSettings(Setup):
    def test_a_hand_edited_file_does_not_crash_it(self):
        self.on()
        for more in (None, "space", 5, {"a": 1}, [None, 3, "nope"]):
            for color in (None, 5, "red", "#12", ["#ffffff"]):
                self.settings(game_keys_more=more, game_keys_color=color)
                self.play()
                frame = self.stream()
                self.assertEqual(frame[self.at("W")], WARM)
                self.assertEqual(self.gk.chosen(), list(BASE))
                self.gk.describe()
                self.gk.summary()
                self.game.kind = ""
                self.gk.poll()
                self.now += OFF_AFTER
                self.gk.poll()

    def test_the_setting_itself_of_the_wrong_shape(self):
        for value in ("yes", 1, [], {}, None, 0, ""):
            self.settings(game_keys=value)
            self.gk.poll()
            self.gk.overlay(self.kb, 100)
            self.gk.describe()

    def test_a_game_check_that_fails_means_no_game(self):
        self.on()

        def boom(now):
            raise OSError("no answer")

        self.gk._source = boom
        self.gk.poll()
        self.now += 10
        self.gk.poll()
        self.assertIsNone(self.gk.overlay(self.kb, 100))

    def test_the_automatic_looks_check_survives_a_broken_game_and_screen(self):
        games = SimpleNamespace(active=lambda now: 1 / 0, lol_active=lambda now: False, dota_active=lambda now: False,
                                rl_active=lambda now: False, racing_active=lambda now: False,
                                elite_active=lambda now: False, wt_active=lambda now: False)
        auto = automations.Automations(SimpleNamespace(games=games))
        with mock.patch.object(automations, "full_screen", side_effect=OSError("no")):
            self.assertEqual(auto.playing(5.0), "")
        with mock.patch.object(automations, "full_screen", return_value=("game", "x.exe")):
            self.assertEqual(auto.playing(5.0), "game")
        with mock.patch.object(automations, "full_screen", return_value=("video", "vlc.exe")):
            self.assertEqual(auto.playing(5.0), "")


class WhatCountsAsAGame(unittest.TestCase):
    """automations.playing: the checks the automatic looks use, with no automatic look switched on."""

    def make(self, **on):
        names = {"cs2": "active", "lol": "lol_active", "dota": "dota_active", "rl": "rl_active", "racing": "racing_active",
                 "elite": "elite_active", "wt": "wt_active"}
        games = SimpleNamespace(**{n: (lambda now, k=k: bool(on.get(k))) for k, n in names.items()})
        return automations.Automations(SimpleNamespace(games=games))

    def test_each_connected_game(self):
        with mock.patch.object(automations, "full_screen", return_value=(None, "")):
            for key in ("cs2", "lol", "dota", "rl", "racing", "elite", "wt"):
                self.assertEqual(self.make(**{key: True}).playing(1.0), key)
            self.assertEqual(self.make().playing(1.0), "")

    def test_a_full_screen_game_but_not_a_video(self):
        with mock.patch.object(automations, "full_screen", return_value=("game", "a.exe")):
            self.assertEqual(self.make().playing(1.0), "game")
        with mock.patch.object(automations, "full_screen", return_value=("video", "vlc.exe")):
            self.assertEqual(self.make().playing(1.0), "")

    def test_it_keeps_nothing_and_changes_no_light(self):
        auto = self.make(cs2=True)
        with mock.patch.object(automations, "full_screen", return_value=(None, "")):
            auto.playing(1.0)
        self.assertIsNone(auto.active)


class TheThread(Setup):
    def test_it_runs_while_wanted_and_stops_when_not(self):
        self.on()
        self.assertTrue(self.gk.wanted())
        self.gk.sync()
        self.assertTrue(self.gk.running())
        self.settings(game_keys=False)
        deadline = time.monotonic() + 4
        while self.gk.running() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(self.gk.running())

    def test_no_keyboard_nothing_runs(self):
        self.on()
        del self.m.devices[self.kb.id]
        self.assertFalse(self.gk.wanted())
        self.gk.sync()
        self.assertFalse(self.gk.running())
        self.m._register(lk.Keyboard("wled:1", "wled", 60))
        self.assertFalse(self.gk.wanted())


if __name__ == "__main__":
    unittest.main()
