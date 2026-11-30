"""A quick start: what a feature only needs while it is on stays out of the start (checked in a fresh Python)."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
LATER = ("openrgb", "onnxruntime", "soundcard", "paho", "obsws_python", "qrcode")


def run(code: str) -> str:
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class LazyImports(unittest.TestCase):
    def test_start_leaves_the_rest_for_later(self):
        out = run("import sys, glowstage.app\n"
                  f"print(','.join(n for n in {LATER!r} if any(m == n or m.startswith(n + '.') for m in sys.modules)))")
        self.assertEqual(out, "", f"the start imports {out}: load it where it is first used")

    def test_openrgb_loads_when_asked_for(self):
        out = run("import sys\n"
                  "from glowstage.devices import openrgb_dev\n"
                  "assert 'openrgb' not in sys.modules\n"
                  "print(openrgb_dev.OpenRGBClient.__name__, openrgb_dev.RGBColor.__name__, 'openrgb' in sys.modules)")
        self.assertEqual(out, "OpenRGBClient RGBColor True")

    def test_a_patched_name_stays_and_comes_back(self):
        from glowstage.devices import openrgb_dev
        fake = mock.Mock()
        with mock.patch.object(openrgb_dev, "OpenRGBClient", fake):
            openrgb_dev._load_openrgb()
            self.assertIs(openrgb_dev.OpenRGBClient, fake)
            self.assertTrue(callable(openrgb_dev.RGBColor))   # (the others still load beside a patched one)
        self.assertIsNot(openrgb_dev.OpenRGBClient, fake)


if __name__ == "__main__":
    unittest.main()
