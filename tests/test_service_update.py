"""The updater's side of Glowstage Service: `Glowstage.exe --install-update ... --from-service` (stops the
service, installs, leaves a note, starts the service), the unpacking the service shares with it, and the
early `--service` branch of the app's main(), which must not touch the user's folders.
"""

import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from glowstage import app, service, updater
from glowstage.paths import SERVICE_NAME

ROOT = Path(__file__).resolve().parent.parent
REAL_NOTE = updater.note_version_for_windows      # (setUp patches it out of run_install)


def isolate_root_logging(case):
    """main() sets up logging for the whole process (logging.basicConfig): give the test an empty root logger
    and put the old one back (closing what the test opened) when it is over."""
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    root.handlers[:] = []

    def restore():
        for h in root.handlers:
            h.close()
        root.handlers[:], root.level = saved
    case.addCleanup(restore)


class FakeControl:
    """The service control manager: records what was done, and what the note looked like when the service started."""

    def __init__(self, log, sdir, stops=True):
        self.log, self.sdir, self.stops = log, sdir, stops
        self.note_at_start = None

    def stop_service(self, name, timeout):
        self.log.append(("stop", name, timeout))
        if self.stops is OSError:
            raise OSError("no such service")
        return self.stops

    def start_service(self, name):
        note = self.sdir / updater.RELAUNCH_FILE
        self.note_at_start = json.loads(note.read_text()) if note.exists() else None
        self.log.append(("start", name))
        return True


class FromService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sdir = self.root / "Service"
        self.sdir.mkdir()
        self.log = []
        self.control = FakeControl(self.log, self.sdir)
        self.target = self.root / "Program Files" / "Glowstage"
        self.argv = ["Glowstage.exe", "--install-update", str(self.target), "--after", "4321", "--from-service", "--session", "7"]
        self.install_ok = True
        for p in (mock.patch.object(updater, "SERVICE_DIR", self.sdir),
                  mock.patch("glowstage.winutil.wait_for_exit", lambda pid, timeout: self.log.append(("wait", pid))),
                  mock.patch.object(updater, "install", self.fake_install),
                  mock.patch.object(updater, "note_version_for_windows",
                                    lambda *a, **k: self.log.append(("apps",)) or True),     # (never the real HKLM)
                  mock.patch.object(updater.subprocess, "Popen")):
            p.start()
            self.addCleanup(p.stop)
        self.popen = updater.subprocess.Popen

    def fake_install(self, source, target, attempts=10):
        self.log.append(("install", target))
        return self.install_ok

    def run_it(self, *extra):
        updater.run_install([*self.argv, *extra], control=self.control)

    def test_the_old_app_closes_then_the_service_stops_then_it_installs_then_the_service_starts(self):
        self.run_it("--minimized")
        self.assertEqual(self.log, [("wait", 4321), ("stop", SERVICE_NAME, 30), ("install", self.target), ("apps",),
                                    ("start", SERVICE_NAME)])

    def test_a_failed_install_leaves_the_version_in_windows_apps_alone(self):
        self.install_ok = False
        self.run_it()
        self.assertNotIn(("apps",), self.log)

    def test_the_new_version_goes_under_the_setup_entry_in_windows_apps(self):
        written = {}

        class FakeKey:
            def __enter__(self): return self
            def __exit__(self, *a): return False

        class FakeRegistry:
            HKEY_LOCAL_MACHINE, KEY_SET_VALUE, KEY_WOW64_64KEY, REG_SZ = "HKLM", 2, 256, 1

            def OpenKey(self, root, path, reserved, access):
                written["open"] = (root, path, access)
                return FakeKey()

            def SetValueEx(self, key, name, reserved, kind, value):
                written["value"] = (name, kind, value)

        self.assertTrue(REAL_NOTE("0.9.20", registry=FakeRegistry()))
        self.assertEqual(written["open"], ("HKLM", r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
                                           r"\{174EE261-6506-4EB0-871C-2CE0CA6EB685}_is1", 2 | 256))
        self.assertEqual(written["value"], ("DisplayVersion", 1, "0.9.20"))

    def test_no_setup_entry_is_no_harm(self):
        class Missing:
            HKEY_LOCAL_MACHINE, KEY_SET_VALUE, KEY_WOW64_64KEY, REG_SZ = "HKLM", 2, 256, 1

            def OpenKey(self, *a):
                raise FileNotFoundError(2, "not there")
        with self.assertLogs("glowstage.updater", "WARNING"):
            self.assertFalse(REAL_NOTE("0.9.20", registry=Missing()))

    def test_the_note_is_there_before_the_service_starts_and_says_where_and_how(self):
        self.run_it("--minimized")
        note = self.control.note_at_start
        self.assertEqual((note["session"], note["args"]), (7, ["--minimized", "--updated"]))
        self.assertAlmostEqual(note["at"], __import__("time").time(), delta=60)
        self.assertEqual([p.name for p in self.sdir.iterdir()], [updater.RELAUNCH_FILE])      # (written aside, moved in place)

    def test_a_window_start_has_no_minimized(self):
        self.run_it()
        self.assertEqual(self.control.note_at_start["args"], ["--updated"])

    def test_a_failed_install_says_so_in_the_note(self):
        self.install_ok = False
        self.run_it()
        self.assertEqual(self.control.note_at_start["args"], ["--update-failed"])
        self.assertEqual(self.log[-1], ("start", SERVICE_NAME))

    def test_stay_closed_leaves_no_note_but_starts_the_service(self):
        self.run_it("--stay-closed")
        self.assertIsNone(self.control.note_at_start)
        self.assertEqual(self.log[-1], ("start", SERVICE_NAME))

    def test_without_a_session_there_is_no_note(self):
        updater.run_install(self.argv[:-2], control=self.control)
        self.assertIsNone(self.control.note_at_start)
        self.assertEqual(self.log[-1], ("start", SERVICE_NAME))

    def test_a_bad_session_number_does_not_stop_the_service_from_starting(self):
        updater.run_install([*self.argv[:-1], "x"], control=self.control)
        self.assertIsNone(self.control.note_at_start)
        self.assertEqual(self.log[-1], ("start", SERVICE_NAME))

    def test_the_app_is_never_started_directly_in_this_mode(self):
        for extra in ((), ("--minimized",), ("--stay-closed",)):
            self.run_it(*extra)
        self.popen.assert_not_called()

    def test_a_service_that_wont_stop_doesnt_stop_the_install(self):
        for stops in (False, OSError):
            self.log.clear()
            self.control.stops = stops
            with self.assertLogs("glowstage.updater", "WARNING"):
                self.run_it()
            self.assertIn(("install", self.target), self.log, stops)
            self.assertEqual(self.log[-1], ("start", SERVICE_NAME))

    def test_a_service_that_wont_start_is_logged_not_raised(self):
        self.control.start_service = mock.Mock(side_effect=OSError("denied"))
        with self.assertLogs("glowstage.updater", "ERROR"):
            self.run_it()

    def test_without_the_flag_it_is_the_same_as_before(self):
        control = mock.Mock()
        argv = ["Glowstage.exe", "--install-update", str(self.target), "--after", "1", "--minimized"]
        with mock.patch.object(updater, "_service_control", return_value=control):
            updater.run_install(argv)
        control.stop_service.assert_not_called()
        control.start_service.assert_not_called()
        self.assertEqual(self.popen.call_args[0][0], [str(self.target / "Glowstage.exe"), "--minimized", "--updated"])
        self.assertEqual(list(self.sdir.iterdir()), [])


class Extract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def zip(self, files):
        path = self.root / "u.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return path

    def test_unpacks_and_returns_the_exe(self):
        exe = updater.extract_update(self.zip({"Glowstage/Glowstage.exe": b"MZ", "Glowstage/_internal/a.pyd": b"x"}), self.root / "out")
        self.assertEqual(exe, self.root / "out" / "Glowstage" / "Glowstage.exe")
        self.assertEqual(exe.read_bytes(), b"MZ")

    def test_what_isnt_an_update_is_refused_and_leaves_nothing(self):
        cases = {"traversal": {"../x.txt": b"x", "Glowstage/Glowstage.exe": b"MZ"}, "absolute": {"/x.txt": b"x"},
                 "backslash absolute": {"\\x.txt": b"x"}, "drive": {"C:x.txt": b"x"}, "stream": {"Glowstage/Glowstage.exe:s": b"x"},
                 "no exe": {"Glowstage/readme.txt": b"x"}}
        for label, files in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                updater.extract_update(self.zip(files), self.root / "out")
            self.assertFalse((self.root / "out").exists(), label)
            self.assertFalse((self.root / "x.txt").exists())

    def test_a_bomb_is_refused(self):
        with mock.patch.object(updater, "MAX_UNPACKED", 3), self.assertRaisesRegex(ValueError, "far more"):
            updater.extract_update(self.zip({"Glowstage/Glowstage.exe": b"MZ MZ MZ"}), self.root / "out")
        self.assertFalse((self.root / "out").exists())

    def test_a_file_that_isnt_a_zip_is_refused(self):
        path = self.root / "u.zip"
        path.write_bytes(b"not a zip")
        with self.assertRaises(zipfile.BadZipFile):
            updater.extract_update(path, self.root / "out")

    def test_an_older_unpack_is_replaced(self):
        (self.root / "out").mkdir()
        (self.root / "out" / "old.txt").write_text("x")
        updater.extract_update(self.zip({"Glowstage/Glowstage.exe": b"MZ"}), self.root / "out")
        self.assertFalse((self.root / "out" / "old.txt").exists())


class EarlyBranch(unittest.TestCase):
    def test_service_mode_runs_the_service_before_touching_the_users_folders(self):
        with tempfile.TemporaryDirectory() as d:
            appdata = Path(d) / "AppData"
            with mock.patch.object(app, "APP_DIR", appdata / "Glowstage"), mock.patch.object(sys, "argv", ["Glowstage.exe", "--service"]), \
                    mock.patch.object(service, "main", return_value=0) as run, \
                    mock.patch.object(app.logging, "basicConfig") as basic, mock.patch.object(app.winutil, "claim_single_instance") as single, \
                    mock.patch.object(app.winutil, "migrate_legacy") as migrate:
                app.main()
            run.assert_called_once()
            basic.assert_not_called()
            single.assert_not_called()
            migrate.assert_not_called()
            self.assertFalse(appdata.exists())

    def test_the_services_exit_code_is_the_programs(self):
        with mock.patch.object(sys, "argv", ["Glowstage.exe", "--service"]), mock.patch.object(service, "main", return_value=2):
            with self.assertRaises(SystemExit) as raised:
                app.main()
        self.assertEqual(raised.exception.code, 2)

    def test_an_install_that_the_service_started_logs_to_the_services_folder(self):
        with tempfile.TemporaryDirectory() as d:
            sdir, appdata = Path(d) / "Service", Path(d) / "AppData" / "Glowstage"
            argv = ["Glowstage.exe", "--install-update", str(Path(d) / "x"), "--from-service"]
            isolate_root_logging(self)
            with mock.patch.object(app, "SERVICE_DIR", sdir), mock.patch.object(app, "APP_DIR", appdata), \
                    mock.patch.object(sys, "argv", argv), mock.patch("glowstage.updater.run_install") as run, \
                    mock.patch.object(app.webfix, "enable_crash_log") as crash_log, \
                    mock.patch.object(sys, "excepthook"), mock.patch.object(app.threading, "excepthook"):
                app.main()
                for h in logging.getLogger().handlers:
                    h.close()      # (the folder is deleted below: the log file must be closed first)
            run.assert_called_once()
            crash_log.assert_not_called()
            self.assertTrue((sdir / "glowstage.log").exists())
            self.assertFalse(appdata.exists())

    def test_importing_the_app_creates_nothing_in_the_users_folders(self):
        """The service imports the app's modules in SYSTEM's profile: that must leave no folder there."""
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "APPDATA": d, "LOCALAPPDATA": d, "ProgramData": d}
            r = subprocess.run([sys.executable, "-c", "import glowstage.app, glowstage.service"], cwd=ROOT, env=env,
                               capture_output=True, text=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            self.assertEqual(list(Path(d).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
