"""The app's life cycle around Windows: a shutdown that was called off, a second start that asks for
the window before it's there, a hotkey that was taken at logon, the effects starting again, the tray
menu. Nothing here touches the real single-instance mutex (the real app may be running), the real
tray or real hotkeys."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import hotkeys
from glowstage.app import App
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk
from tests.test_hotkeys_custom import THREE, Base as HotkeyBase


class EffectsAgain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))

    def tearDown(self):
        self.m.engine.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def test_the_engine_runs_again_after_a_stop(self):
        self.m.engine.start()
        self.m.engine.stop()
        self.m.engine._thread.join(2)
        self.assertFalse(self.m.engine._thread.is_alive())
        self.m.engine.restart()
        self.assertTrue(self.m.engine._thread.is_alive())
        self.m.engine.restart()                        # (running: nothing to do)
        self.assertTrue(self.m.engine._thread.is_alive())

    def test_a_shutdown_called_off_gives_every_light_its_state_back(self):
        kb = lk.Keyboard("kb", "wled", 5)
        self.m._register(kb)
        sent = []
        self.m.workers["kb"] = SimpleNamespace(submit=lambda st, instant=False: sent.append(st))
        self.m.states["kb"] = LightState.from_dict({"on": True, "mode": "color", "color": "#123456"})
        self.m.engine.start()
        self.m.engine.stop()
        self.m.resume_after_shutdown_called_off()
        self.assertEqual(sent, [self.m.states["kb"]])
        self.assertTrue(self.m.engine._thread.is_alive())


class TheWindow(unittest.TestCase):
    def fake(self, window=None):
        shown = []
        app = SimpleNamespace(window=window, _show_asked=False, _quitting=False, config={"settings": {}})
        app.show_window = lambda: (shown.append(1), App.show_window(app))[1]
        return app, shown

    def test_asked_before_the_window_is_there_it_shows_when_the_page_is(self):
        app, shown = self.fake()
        App.show_window(app)
        self.assertTrue(app._show_asked)
        destroyed = []
        app.window = SimpleNamespace(show=lambda: None, restore=lambda: None, on_top=False,
                                     destroy=lambda: destroyed.append(1))
        App._on_loaded(app)
        deadline = time.monotonic() + 2
        while not shown and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(shown, [1])
        self.assertFalse(app._show_asked)
        self.assertEqual(destroyed, [])

    def test_a_window_that_cant_show_yet_doesnt_raise(self):
        def refuse():
            raise RuntimeError("not ready")
        app, _ = self.fake(SimpleNamespace(show=refuse, restore=refuse, on_top=False))
        with self.assertLogs("glowstage.app", "WARNING"):
            App.show_window(app)                      # (no exception: the thread that waits for starts lives on)

    def test_quit_from_the_tray_before_the_page_is_there_closes_it_when_it_is(self):
        destroyed = []
        app, _ = self.fake(SimpleNamespace(destroy=lambda: destroyed.append(1)))
        app._quitting = True
        App._on_loaded(app)
        self.assertEqual(destroyed, [1])


class TakenAtLogon(HotkeyBase):
    def test_a_taken_key_is_tried_again_at_the_next_sync(self):
        self.refused.add((THREE, ord("S")))
        self.hk._sync_now()
        self.assertEqual(self.hk.taken, {"show": "Ctrl+Alt+Shift+S"})
        self.assertIsNone(self.hk._applied)          # (so sync() doesn't think there's nothing to do)
        self.refused.clear()
        self.hk._sync_now()
        self.assertEqual(self.hk.taken, {})
        self.assertIsNotNone(self.hk._applied)


class TrayNames(unittest.TestCase):
    def test_an_ampersand_in_a_preset_name_shows(self):
        from glowstage.tray import Tray
        tmp = tempfile.TemporaryDirectory()
        try:
            m = DeviceManager(Config(Path(tmp.name) / "config.json"))
            m.config["presets"].append({"name": "Rock & Roll", "all": {"mode": "color", "color": "#ff0000"}})
            tray = Tray.__new__(Tray)
            tray.app = SimpleNamespace(manager=m, config=m.config, show_window=lambda: None, show_window_soon=lambda: None)
            items = list(tray._items())
            presets = next(i for i in items if str(i.text) == "Presets")
            # (a long list is grouped: look in the submenus of the groups too)
            names = [str(x.text) for i in presets.submenu.items for x in (i.submenu.items if i.submenu else [i])]
            self.assertIn("Rock && Roll", names)
            m._stop.set()
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
