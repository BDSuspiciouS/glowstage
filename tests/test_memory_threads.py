"""numpy's OpenBLAS is held to one thread (glowstage/__init__.py), so it doesn't set aside a work
buffer for every core: close to half a gigabyte on a 16-core PC. Checked in a fresh Python, since
this test run has imported numpy long before."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROBE = r"""
import ctypes, sys
from ctypes import wintypes as wt
sys.path.insert(0, ROOT)
import glowstage, numpy, os

class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]

c = PMC(); c.cb = ctypes.sizeof(c)
k = ctypes.WinDLL("kernel32")
k.GetCurrentProcess.restype = ctypes.c_void_p
k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD]
k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
print(os.environ.get("OPENBLAS_NUM_THREADS"), c.PrivateUsage // 2**20)
"""


def probe(**env):
    clean = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
    out = subprocess.run([sys.executable, "-c", PROBE.replace("ROOT", repr(str(ROOT)))], env={**clean, **env},
                         capture_output=True, text=True, timeout=60)
    threads, private = out.stdout.split()
    return threads, int(private)


@unittest.skipUnless(sys.platform == "win32", "Windows memory counters")
class OneBlasThread(unittest.TestCase):
    def test_numpy_after_glowstage_holds_little(self):
        threads, private = probe()
        self.assertEqual(threads, "1")
        self.assertLess(private, 150)          # (with a buffer per core it was ~500 MB on 16 cores)

    def test_a_value_you_set_stays(self):
        threads, _ = probe(OPENBLAS_NUM_THREADS="2")
        self.assertEqual(threads, "2")


if __name__ == "__main__":
    unittest.main()
