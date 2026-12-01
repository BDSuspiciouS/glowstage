"""The idle app holds little: numpy's math library (OpenBLAS) isn't woken at import or by a fade or a
look, because its first matrix product sets aside ~30 MB for good. The heavy parts stay out of the
import path (see also test_startup). Measured in a fresh Python, since this test run has woken
everything long ago."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

from glowstage import effects
from tests.test_new_looks import frames

ROOT = Path(__file__).resolve().parents[1]

PROBE = r"""
import ctypes, sys, tempfile, pathlib, os
from ctypes import wintypes as wt
sys.path.insert(0, ROOT)

class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]

k = ctypes.WinDLL("kernel32")
k.GetCurrentProcess.restype = ctypes.c_void_p
k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD]

def private():
    c = PMC(); c.cb = ctypes.sizeof(c)
    k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PrivateUsage / 2**20

import glowstage.app
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.effects import blend, EFFECTS
from glowstage.state import LightState
m = DeviceManager(Config(pathlib.Path(tempfile.mkdtemp()) / "config.json"))
after_import = private()
""" + "\n"


def probe(code: str) -> list:
    script = PROBE.replace("ROOT", repr(str(ROOT))) + code
    out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120,
                         env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
    assert out.returncode == 0, out.stderr
    return [float(v) for v in out.stdout.split()]


@unittest.skipUnless(sys.platform == "win32", "Windows memory counters")
class OpenBlasStaysAsleep(unittest.TestCase):
    def test_the_app_and_its_manager_hold_little_once_built(self):
        (held,) = probe("print(after_import)")
        self.assertLess(held, 60)               # (it was ~72 with the inverse matrices worked out by numpy.linalg)

    def test_a_fade_between_two_colors_does_not_wake_it(self):
        before, after = probe("blend((255, 0, 0), (0, 0, 255), [0.0, 0.5, 1.0])\nprint(after_import, private())")
        self.assertLess(after - before, 15)     # (OpenBLAS: +32)

    def test_the_matrix_and_disco_ball_looks_do_not_either(self):
        before, after = probe(
            "st = LightState().patched({'mode': 'effect', 'speed': 50})\n"
            "for fx in ('matrix', 'disco_ball'):\n"
            "    EFFECTS[fx].render(1.0, 60, st, {'seed': 7}, {})\n"
            "print(after_import, private())")
        self.assertLess(after - before, 15)


class SameNumbersAsBefore(unittest.TestCase):
    def test_the_hand_made_inverses_are_the_real_ones(self):
        for matrix, inverse in ((effects._LMS, effects._LMS_INV), (effects._LAB, effects._LAB_INV)):
            np.testing.assert_allclose(inverse, np.linalg.inv(matrix), rtol=0, atol=1e-12)
            np.testing.assert_allclose(inverse @ matrix, np.eye(3), rtol=0, atol=1e-12)

    def test_the_matrix_product_is_the_same_as_at(self):
        rng = np.random.default_rng(3)
        for shape in ((5, 3, 3), (40, 7, 3), (1, 3, 3)):
            a, b = rng.random(shape[:2]), rng.random(shape[1:])
            np.testing.assert_allclose(effects._matmul(a, b), a @ b, rtol=0, atol=1e-12)

    def test_a_blend_still_runs_from_one_color_to_the_other(self):
        out = effects.blend((255, 0, 0), (0, 0, 255), [0.0, 0.5, 1.0])
        self.assertEqual(out.shape, (3, 3))
        self.assertEqual(out[0].tolist(), [255.0, 0.0, 0.0])
        self.assertEqual(out[2].tolist(), [0.0, 0.0, 255.0])
        self.assertGreater(out[1][0], 60)                   # (a clear magenta between them, not a muddy purple)
        self.assertGreater(out[1][2], 60)

    def test_the_looks_that_multiply_matrices_still_light_up(self):
        for fx in ("matrix", "disco_ball"):
            a = frames(fx, 1, n=40, fps=10)
            self.assertEqual(a.shape[1:], (40, 3))
            self.assertGreater(a.max(), 0)


if __name__ == "__main__":
    unittest.main()
