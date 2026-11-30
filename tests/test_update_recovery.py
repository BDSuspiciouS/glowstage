"""An install that is cut off halfway (power cut, process killed) is undone at the next start: the old
files come back from _old, the half-placed new ones go, and the same version isn't tried again at once.
Temp folders and fakes only: nothing is downloaded or installed."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from glowstage import online, updater
from glowstage.config import Config
from glowstage.updater import AutoUpdate, Updater
from tests.nosleep import no_sleep_in

OLD_FILES = {"Glowstage.exe": b"old exe", "_internal/a.dll": b"old a", "_internal/b.pyd": b"old b",
             "_internal/gone.txt": b"only in the old version"}
NEW_FILES = {"Glowstage.exe": b"new exe", "_internal/a.dll": b"new a", "_internal/b.pyd": b"new b",
             "_internal/extra/c.dat": b"only in the new version"}


class Cut(BaseException):
    """The power goes: nothing in install() may catch this one."""


def write(folder: Path, files: dict) -> None:
    for rel, data in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(data)


def snapshot(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and "_old" not in p.relative_to(folder).parts}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.target, self.source = self.root / "app", self.root / "new"
        write(self.target, OLD_FILES)
        write(self.source, NEW_FILES)
        for p in (no_sleep_in(updater),
                  mock.patch.object(updater, "VERSION", "0.9.10")):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def cut_after(self, n: int):
        """Make the n-th file operation of an install fail (n = 0: the first)."""
        count = [0]
        real_replace, real_copy = updater._replace, updater.shutil.copy2

        def step():
            if count[0] == n:
                raise Cut()
            count[0] += 1

        def replace(*a, **k):
            step()
            return real_replace(*a, **k)

        def copy(*a, **k):
            step()
            return real_copy(*a, **k)

        stack = mock.patch.object(updater, "_replace", replace), mock.patch.object(updater.shutil, "copy2", copy)
        return stack

    def total_steps(self) -> int:
        return 2 * len(set(OLD_FILES) & set(NEW_FILES)) + len(set(NEW_FILES) - set(OLD_FILES))     # (a move and a copy, or a copy)

    def install_cut_at(self, n: int) -> None:
        a, b = self.cut_after(n)
        with a, b, self.assertRaises(Cut):
            updater.install(self.source, self.target)


class Recovery(Base):
    def test_a_cut_off_install_is_undone_to_exactly_the_old_files_at_every_step(self):
        steps = self.total_steps()
        for n in range(steps):
            with self.subTest(cut_after=n):
                self.tearDown(), self.setUp()
                self.install_cut_at(n)
                self.assertTrue((self.target / "_old" / updater.MARKER).exists())
                self.assertEqual(updater.recover_interrupted(self.target), "0.9.10")
                self.assertEqual(snapshot(self.target), OLD_FILES)
                self.assertFalse((self.target / "_old").exists())

    def test_the_marker_is_written_before_anything_moves(self):
        self.install_cut_at(0)
        info = json.loads((self.target / "_old" / updater.MARKER).read_text())
        self.assertEqual(set(info["replaces"]), {"Glowstage.exe", "_internal/a.dll", "_internal/b.pyd"})
        self.assertEqual(info["adds"], ["_internal/extra/c.dat"])
        self.assertEqual(snapshot(self.target), OLD_FILES)

    def test_the_exe_moves_last_so_the_old_app_can_start_until_then(self):
        self.install_cut_at(self.total_steps() - 2)       # (cut just before the exe's own move)
        self.assertEqual((self.target / "Glowstage.exe").read_bytes(), b"old exe")

    def test_a_recovery_that_is_cut_off_too_and_run_again_still_ends_right(self):
        steps = self.total_steps()
        for n in range(1, steps):
            for k in range(4):
                with self.subTest(install_cut_after=n, recovery_cut_after=k):
                    self.tearDown(), self.setUp()
                    self.install_cut_at(n)
                    count = [0]
                    real = updater._replace

                    def replace(*a, **kw):
                        if count[0] == k:
                            raise Cut()
                        count[0] += 1
                        return real(*a, **kw)

                    with mock.patch.object(updater, "_replace", replace):
                        try:
                            updater.recover_interrupted(self.target)
                        except Cut:
                            pass
                    updater.recover_interrupted(self.target)
                    self.assertEqual(snapshot(self.target), OLD_FILES)
                    self.assertFalse((self.target / "_old").exists())

    def test_a_recovery_that_cant_move_a_file_keeps_the_marker_for_the_next_start(self):
        self.install_cut_at(self.total_steps() - 1)
        with mock.patch.object(updater, "_replace", side_effect=OSError("held")):
            self.assertIsNone(updater.recover_interrupted(self.target))
        self.assertTrue((self.target / "_old" / updater.MARKER).exists())
        self.assertEqual(updater.recover_interrupted(self.target), "0.9.10")
        self.assertEqual(snapshot(self.target), OLD_FILES)

    def test_an_unreadable_marker_is_left_alone(self):
        (self.target / "_old").mkdir()
        (self.target / "_old" / updater.MARKER).write_text("{ not json")
        (self.target / "_old" / "keep.bin").write_bytes(b"x")
        self.assertIsNone(updater.recover_interrupted(self.target))
        self.assertTrue((self.target / "_old" / "keep.bin").exists())
        self.assertFalse(updater.install(self.source, self.target))      # (and it doesn't install over it)
        self.assertEqual(snapshot(self.target), OLD_FILES)

    def test_a_marker_that_points_outside_the_folder_is_not_followed(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(b"mine")
        (self.target / "_old").mkdir()
        (self.target / "_old" / updater.MARKER).write_text(json.dumps(
            {"version": "1", "pid": 0, "replaces": [], "adds": ["../outside.txt"]}))
        self.assertIsNone(updater.recover_interrupted(self.target))
        self.assertEqual(outside.read_bytes(), b"mine")

    def test_an_install_that_is_running_right_now_is_not_touched(self):
        self.install_cut_at(2)
        with mock.patch.object(updater, "_still_running", return_value=True):
            self.assertIsNone(updater.recover_interrupted(self.target))
        self.assertTrue((self.target / "_old" / updater.MARKER).exists())

    def test_nothing_to_recover_does_nothing(self):
        self.assertIsNone(updater.recover_interrupted(self.target))
        self.assertEqual(snapshot(self.target), OLD_FILES)

    def test_the_next_install_after_a_cut_off_one_starts_from_the_old_files_and_finishes(self):
        self.install_cut_at(3)
        self.assertTrue(updater.install(self.source, self.target))
        self.assertEqual(snapshot(self.target), {**NEW_FILES, "_internal/gone.txt": OLD_FILES["_internal/gone.txt"]})
        self.assertFalse((self.target / "_old").exists())


class Finished(Base):
    def test_a_finished_install_leaves_no_marker_and_no_old_folder(self):
        self.assertTrue(updater.install(self.source, self.target))
        self.assertFalse((self.target / "_old").exists())
        self.assertEqual((self.target / "Glowstage.exe").read_bytes(), b"new exe")
        self.assertEqual((self.target / "_internal/extra/c.dat").read_bytes(), NEW_FILES["_internal/extra/c.dat"])

    def test_a_failure_in_the_middle_puts_the_old_version_back_by_itself(self):
        real, count = updater.shutil.copy2, [0]

        def copy(*a, **k):
            count[0] += 1
            if count[0] == 3:
                raise OSError("disk full")
            return real(*a, **k)

        with mock.patch.object(updater.shutil, "copy2", copy):
            self.assertFalse(updater.install(self.source, self.target))
        self.assertEqual(snapshot(self.target), OLD_FILES)
        self.assertFalse((self.target / "_old").exists())

    def test_clean_up_removes_an_unmarked_old_folder_and_keeps_a_marked_one(self):
        old = self.target / "_old"
        write(old, {"x.bin": b"leftover"})
        with mock.patch.object(updater, "INSTALL_DIR", self.target), mock.patch.object(updater, "UPDATE_DIR", self.root / "update"):
            updater.clean_up()
            self.assertFalse(old.exists())
            self.install_cut_at(3)
            updater.clean_up()
            self.assertTrue((old / updater.MARKER).exists())
            self.assertEqual(updater.recover_interrupted(self.target), "0.9.10")
            self.assertEqual(snapshot(self.target), OLD_FILES)


class NoLoop(Base):
    def setUp(self):
        super().setUp()
        self.config = Config(self.root / "config.json")
        self.config["settings"]["restore_on_launch"] = True
        self.config["settings"]["auto_update"] = True
        self.online = online.Online(self.config, lambda: None)
        self.online.cache["latest"] = {"version": "0.9.11", "url": f"https://github.com/{online.REPO}/releases/tag/v0.9.11"}
        self.clock = [1_000_000.0]
        self.popen = mock.patch.object(updater.subprocess, "Popen").start()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(updater, "can_install", lambda folder=None: True).start()
        mock.patch.object(updater, "UPDATE_DIR", self.root / "update").start()
        mock.patch.object(updater, "VERSION", "0.9.9").start()
        mock.patch.object(online, "VERSION", "0.9.9").start()     # (the app itself may be 0.9.11 by now)
        self.auto = AutoUpdate(self.config, self.online, Updater(lambda: None, lambda: None), lambda: False,
                               idle=lambda: updater.IDLE_AFTER + 60, now=lambda: self.clock[0])
        exe = self.root / "update" / "0.9.11" / "Glowstage" / "Glowstage.exe"
        write(exe.parent.parent, {"Glowstage/Glowstage.exe": b"x"})
        (self.root / "update" / updater.READY_FILE).write_text(json.dumps({"version": "0.9.11", "exe": str(exe)}))

    def tearDown(self):
        self.config.closed = True
        super().tearDown()

    def test_a_cut_off_version_is_not_tried_again_today_but_is_after_a_day(self):
        self.auto.note_cut_off("0.9.11")
        self.assertEqual(self.auto.tick(), "")
        self.assertFalse(self.auto.install_on_quit())
        self.popen.assert_not_called()
        self.clock[0] += updater.RETRY_AFTER + 1
        self.assertEqual(self.auto.tick(), "install")

    def test_another_version_is_not_held_back(self):
        self.auto.note_cut_off("0.9.8")
        self.assertEqual(self.auto.tick(), "install")


if __name__ == "__main__":
    unittest.main()
