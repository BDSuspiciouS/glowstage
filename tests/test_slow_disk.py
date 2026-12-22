import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import games, updater
from glowstage.config import Config

WAITS = 3.0      # (waiting for the disk would take longer than this; a busy machine never stalls a call that long)


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class SlowDisk(unittest.TestCase):
    """A Steam library on a hard disk that spun down: the window must never wait for it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cfg = Path(self.tmp.name) / "cfg"
        self.cfg.mkdir()
        self.gate = threading.Event()                  # (the "disk" answers when this is set)
        self._find, self._find_dota = games.find_cs2, games.find_dota2
        games.find_dota2 = lambda: None
        self._find_rl, games.find_rocket_league = games.find_rocket_league, lambda: None
        games.find_cs2 = self.slow_find
        self.g = games.Games(Config(Path(self.tmp.name) / "config.json"), lambda: None)

    def tearDown(self):
        self.gate.set()
        with self.g.config.lock:
            self.g.config.closed = True
        games.find_cs2, games.find_dota2, games.find_rocket_league = self._find, self._find_dota, self._find_rl
        self.tmp.cleanup()

    def slow_find(self):
        self.gate.wait(10)
        return self.cfg

    def test_the_window_doesnt_wait(self):
        started = time.monotonic()
        first = self.g.describe()["cs2"]
        self.assertLess(time.monotonic() - started, WAITS)       # (the disk hasn't answered yet)
        self.assertFalse(first["found"])            # not known yet: looked up in the background
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.g.describe()["cs2"]["found"]))
        self.gate.clear()                           # (a second look would wait for the disk again)
        started = time.monotonic()
        self.assertTrue(self.g.describe()["cs2"]["found"])
        self.assertLess(time.monotonic() - started, WAITS)

    def test_connecting_looks_right_away(self):
        self.gate.set()
        self.g._listen = lambda: None
        self.g.connect()
        d = self.g.describe()["cs2"]
        self.assertTrue(d["found"] and d["connected"] and d["fileThere"])
        self.g.disconnect()
        self.assertFalse(self.g.describe()["cs2"]["fileThere"])



class SlowOpenRGBFolder(unittest.TestCase):
    """The window asks where OpenRGB.exe is every second: a slow folder must not hold it up."""

    def setUp(self):
        from glowstage.devices import openrgb_dev
        self.mod = openrgb_dev
        self.p = openrgb_dev.OpenRGBProvider({}, lambda: None)
        self.looks = 0
        self.gate = threading.Event()                  # (the "folder" answers when this is set)
        self.gate.set()                                # (the first look just answers)
        self.p.exe_path = self.slow_exe

    def tearDown(self):
        self.gate.set()

    def slow_exe(self):
        self.looks += 1
        self.gate.wait(10)
        return Path("C:/OpenRGB/OpenRGB.exe")

    def test_the_answer_is_kept(self):
        self.assertEqual(self.p.found()[0], Path("C:/OpenRGB/OpenRGB.exe"))   # (the first time: looked up)
        self.gate.clear()                                                     # (another look would wait for the folder)
        started = time.monotonic()
        for _ in range(5):
            self.p.found()
        self.assertLess(time.monotonic() - started, WAITS)
        self.assertEqual(self.looks, 1)

    def test_an_old_answer_is_renewed_in_the_background(self):
        self.p.found()
        at, key, exe, bundled = self.p._found
        self.p._found = (at - self.mod.FIND_EVERY - 1, key, exe, bundled)
        self.gate.clear()                                                     # (the new look waits for the folder)
        started = time.monotonic()
        self.p.found()
        self.assertLess(time.monotonic() - started, WAITS)
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.p._found[0] >= at))   # (renewed: no longer the aged stamp; the clock ticks coarsely)
        self.assertEqual(self.looks, 2)

    def test_a_path_you_set_counts_at_once(self):
        self.p.found()
        self.p.settings["path"] = "D:/Tools/OpenRGB.exe"
        self.p.found()
        self.assertEqual(self.looks, 2)


class SlowUpdateFolder(unittest.TestCase):
    """The window asks every second whether an update is ready: a disk that is busy must not make it wait."""

    def setUp(self):
        self.gate = threading.Event()                  # (the "disk" answers when this is set)
        self.gate.set()
        self.addCleanup(self.gate.set)
        self.ready, self.looks = {"version": "9.9.9"}, 0
        for name, fake in (("ready_update", self.slow_ready), ("can_install", lambda folder=None: True)):
            patch = mock.patch.object(updater, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.u = updater.Updater(lambda: None, lambda: None)

    def slow_ready(self):
        self.looks += 1
        found = self.ready
        self.gate.wait(10)
        return found

    def outdate(self):
        """The answer the window has is old now."""
        with self.u._look_lock:
            self.u._looked_at -= updater.LOOK_EVERY + 1

    def timed(self):
        started = time.monotonic()
        d = self.u.describe()
        self.assertLess(time.monotonic() - started, WAITS)
        return d["ready"], d["canInstall"]

    def test_a_quick_disk_answers_the_first_question(self):
        self.assertTrue(wait_for(lambda: self.timed() == ("9.9.9", True)))

    def test_the_answer_is_kept_for_a_while(self):
        self.assertTrue(wait_for(lambda: self.timed() == ("9.9.9", True)))
        looks = self.looks
        for _ in range(20):
            self.timed()
        self.assertEqual(self.looks, looks)

    def test_a_busy_disk_gives_the_last_answer_and_is_asked_once(self):
        self.assertTrue(wait_for(lambda: self.timed() == ("9.9.9", True)))
        looks = self.looks
        self.gate.clear()
        self.ready = None
        self.outdate()
        for _ in range(5):
            self.assertEqual(self.timed(), ("9.9.9", True))
        self.assertEqual(self.looks, looks + 1)        # (not a thread more for every second it takes)
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.timed() == ("", True)))

    def test_a_look_from_before_a_change_has_no_say(self):
        self.gate.clear()
        self.ready = None
        self.assertEqual(self.timed()[0], "")          # (this look saw no update, and hangs)
        self.ready = {"version": "9.9.9"}
        self.u._look_again()                           # (the download is done)
        self.timed()
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.timed() == ("9.9.9", True)))
        time.sleep(0.05)
        self.assertEqual(self.timed(), ("9.9.9", True))

    def test_a_look_that_fails_keeps_the_last_answer(self):
        self.assertTrue(wait_for(lambda: self.timed() == ("9.9.9", True)))
        with mock.patch.object(updater, "ready_update", side_effect=RuntimeError("odd")):
            self.outdate()
            self.assertEqual(self.timed(), ("9.9.9", True))
            self.assertTrue(wait_for(lambda: self.u._looking is None))
        self.assertEqual(self.timed(), ("9.9.9", True))


if __name__ == "__main__":
    unittest.main()
