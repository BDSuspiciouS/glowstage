"""One look that fails on one light doesn't stop the other lights in that frame, and the failure is
logged once, not thirty times a second."""

import tempfile
import time
import unittest
from pathlib import Path

from glowstage.config import Config
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk


class OneLightFails(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.a, self.b = lk.Keyboard("a", "wled", 5), lk.Keyboard("b", "wled", 5)
        for d in (self.a, self.b):
            self.m._register(d)
            d.streaming = True
        self.m.states["a"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "fire"})
        self.m.states["b"] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.real = EFFECTS["fire"].render
        EFFECTS["fire"].render = lambda *args: 1 / 0

    def tearDown(self):
        EFFECTS["fire"].render = self.real
        self.m._stop.set()
        self.tmp.cleanup()

    def frame(self, at):
        self.m.engine._last.clear()
        self.m.engine._frame(at)

    def test_the_others_are_still_drawn_and_it_is_logged_once(self):
        with self.assertLogs("glowstage.engine", "ERROR") as logs:
            for k in range(3):
                self.frame(time.monotonic() + k)
        self.assertEqual(len(self.b.frames), 3)
        self.assertEqual(self.a.frames, [])
        self.assertEqual(len(logs.records), 1)


if __name__ == "__main__":
    unittest.main()
