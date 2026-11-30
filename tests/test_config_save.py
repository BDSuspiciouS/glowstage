"""Saving the settings: a file held for a moment (a virus scanner, a backup program) is tried again
shortly, instead of nothing being kept until some later change."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import config as config_module
from glowstage.config import Config


class Saving(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.c = Config(self.path)

    def tearDown(self):
        if self.c._timer:
            self.c._timer.cancel()
        self.tmp.cleanup()

    def test_a_held_file_is_tried_again(self):
        self.c["settings"]["theme"] = "light"
        real = config_module.os.replace
        held = [1]

        def replace(src, dst):
            if held:
                held.pop()
                raise PermissionError(32, "used by another process")
            return real(src, dst)
        with mock.patch.object(config_module.os, "replace", replace):
            with self.assertLogs("glowstage.config", "WARNING"):
                self.c.save_now()                            # (no exception: it says so and tries again)
            self.assertIsNotNone(self.c._timer)
            self.c._timer.cancel()
            self.c._timer.function()                         # (the retry, without waiting five seconds)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["settings"]["theme"], "light")

    def test_a_normal_save(self):
        self.c["settings"]["theme"] = "dark"
        self.c.save_now()
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["settings"]["theme"], "dark")
        self.assertIsNone(self.c._timer)


if __name__ == "__main__":
    unittest.main()
