"""Where the app uses Glowstage Service (servicelink.py): OpenRGB, updates, the Start menu entry, the quit paths,
the crash exit code, the report and the line in Setup. The service itself is a fake (servicelink's functions are
replaced), every folder is a temporary one, and nothing is started, installed or killed: no OpenRGB, no process,
no Windows service, no scheduled task and no real Start menu or settings folder is touched."""

import contextlib
import hashlib
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from glowstage import app as app_module
from glowstage import api as api_module
from glowstage import diagnostics, paths, servicelink, updater, winutil
from glowstage.devices import openrgb_dev, openrgb_install
from glowstage.devices.openrgb_dev import OpenRGBProvider
from tests import test_api_inputs, test_auto_update as tau
from tests.test_diagnostics import FakeApp

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_ui_runner.js"


class FakeService:
    """servicelink's functions, replaced: what was asked is written down in `calls`, in order."""

    def __init__(self, running=True, start=True, error="The service said no."):
        self.running, self.start_ok, self.error = running, start, error
        self.calls: list[tuple] = []
        self.refuse = False
        self.helloed = threading.Event()
        self.threads: dict = {}

    def install(self, test):
        for name, fn in (("available", self.available), ("openrgb_start", self.openrgb_start),
                         ("openrgb_stop", self.openrgb_stop), ("install_update", self.install_update),
                         ("hello", self.hello), ("bye", self.bye), ("last_error", lambda: self.error)):
            p = mock.patch.object(servicelink, name, fn)
            p.start()
            test.addCleanup(p.stop)
        return self

    def available(self):
        return self.running

    def openrgb_start(self, port):
        self.calls.append(("openrgb_start", port))
        return port if self.start_ok else None

    def openrgb_stop(self):
        self.calls.append(("openrgb_stop",))
        return True

    def install_update(self, zip_path, sig_path, then):
        self.calls.append(("install_update", Path(zip_path), Path(sig_path), then))
        return not self.refuse

    def hello(self, beat=None):
        self.calls.append(("hello",))
        self.threads["hello"] = threading.current_thread()
        self.helloed.set()
        return True

    def bye(self):
        self.calls.append(("bye",))
        self.threads["bye"] = threading.current_thread()
        return True


# ---- OpenRGB ------------------------------------------------------------------------------------

class OpenRGBStart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.managed = root / "OpenRGB" / "OpenRGB-1.1" / "OpenRGB.exe"       # (what the app downloaded itself)
        self.custom = root / "mine" / "OpenRGB.exe"
        for exe in (self.managed, self.custom):
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")
        self.service = FakeService().install(self)
        self.events: list[tuple] = []
        self.task_current = True
        self.task_ok = True
        self.told = []
        self.patches = [
            mock.patch.object(openrgb_install, "TARGET", root / "OpenRGB"),
            mock.patch.object(openrgb_dev, "bundled_exe", lambda: None),
            mock.patch.object(winutil, "openrgb_task_current", lambda exe: self.task_current),
            mock.patch.object(winutil, "run_openrgb_task", self.run_task),
            mock.patch.object(winutil, "create_openrgb_task", lambda exe, args, timeout=120: True),
            mock.patch.object(openrgb_dev, "ctypes", mock.Mock(windll=mock.Mock(shell32=mock.Mock(ShellExecuteW=self.prompt))))]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.p = OpenRGBProvider({}, lambda: self.told.append((self.p.status, self.p.message)))

    def run_task(self, port=None):
        self.events.append(("task", port))
        return self.task_ok

    def prompt(self, *args):
        self.events.append(("prompt",))
        return 42

    def launch(self, exe, port=6742):
        self.p._launch_elevated(exe, self.p._args(exe, port), port)

    def test_the_apps_own_openrgb_is_started_by_the_service(self):
        self.launch(self.managed, 6743)
        self.assertEqual(self.service.calls, [("openrgb_start", 6743)])
        self.assertEqual(self.events, [])                       # (no task, no prompt)

    def test_the_window_hears_that_it_is_getting_ready(self):
        self.launch(self.managed)
        self.assertEqual(self.told, [("launching", "Getting OpenRGB ready…")])       # (not the "Windows is asking" card)

    def test_a_custom_openrgb_keeps_the_task(self):
        self.launch(self.custom, 6750)
        self.assertEqual(self.service.calls, [])
        self.assertEqual(self.events, [("task", 6750)])

    def test_without_the_service_it_is_the_task_as_before(self):
        self.service.running = False
        self.launch(self.managed, 6750)
        self.assertEqual(self.service.calls, [])
        self.assertEqual(self.events, [("task", 6750)])
        self.assertEqual(self.told, [])

    def test_a_service_that_fails_falls_back_to_the_task(self):
        self.service.start_ok = False
        with self.assertLogs(openrgb_dev.log, "WARNING") as logged:
            self.launch(self.managed, 6744)
        self.assertEqual(self.service.calls, [("openrgb_start", 6744)])
        self.assertEqual(self.events, [("task", 6744)])
        self.assertIn("The service said no.", logged.output[0])       # (and the reason is in the log)

    def test_a_service_that_fails_and_a_task_that_fails_ends_in_the_prompt(self):
        self.service.start_ok = False
        self.task_ok = False
        self.launch(self.managed, 6744)
        self.assertEqual([e[0] for e in self.events], ["task", "prompt"])

    def test_which_openrgb_counts_as_the_apps_own(self):
        self.assertTrue(OpenRGBProvider._managed(self.managed))
        self.assertFalse(OpenRGBProvider._managed(self.custom))
        self.assertFalse(OpenRGBProvider._managed(Path(self.tmp.name) / "OpenRGB" / ".." / "mine" / "OpenRGB.exe"))
        self.assertFalse(OpenRGBProvider._managed(Path(r"C:\Program Files\OpenRGB\OpenRGB.exe")))

    def services_copy(self, setup=True):
        secure = Path(self.tmp.name) / "Glowstage OpenRGB"
        for p in (mock.patch.object(winutil, "SECURE_OPENRGB_DIR", secure),
                  mock.patch.object(openrgb_dev, "SETUP_INSTALLED", setup),
                  mock.patch.object(openrgb_dev, "INSTALLED_EXE", Path(self.tmp.name) / "none" / "OpenRGB.exe")):
            p.start()
            self.addCleanup(p.stop)
        return secure / "OpenRGB.exe"

    def test_from_the_setup_with_no_openrgb_of_its_own_it_is_the_services_copy(self):
        # (the service gets it the first time: it needn't be there for the app to count on it)
        exe = self.services_copy()
        self.assertEqual(self.p.exe_path(), exe)
        self.assertFalse(exe.exists())

    def test_a_copy_from_the_zip_or_without_the_service_has_no_such_openrgb(self):
        self.services_copy(setup=False)
        self.assertIsNone(self.p.exe_path())
        self.services_copy(setup=True)
        self.service.running = False
        self.assertIsNone(self.p.exe_path())

    def test_an_openrgb_of_its_own_comes_first(self):
        self.services_copy()
        self.p.settings["path"] = str(self.custom)
        self.assertEqual(self.p.exe_path(), self.custom)

    def test_the_services_copy_always_starts_through_the_service_even_when_not_asked_as_administrator(self):
        self.services_copy()
        with mock.patch.object(openrgb_dev, "openrgb_running", lambda: True), \
                mock.patch.object(openrgb_dev.subprocess, "Popen") as popen:
            self.p.launch(elevated=False)
        popen.assert_not_called()
        self.assertEqual(self.service.calls, [("openrgb_start", self.p.port)])
        self.assertEqual(self.events, [])

    def test_when_the_service_cant_start_its_copy_there_is_no_task_and_no_prompt(self):
        exe = self.services_copy()
        self.service.start_ok = False
        with self.assertRaises(OSError) as caught:
            self.launch(exe, 6745)
        self.assertIn("The service said no.", str(caught.exception))
        self.assertEqual(self.events, [])

    def test_kill_asks_the_service_first(self):
        fake_run = mock.Mock(side_effect=lambda *a, **k: self.service.calls.append(("taskkill",)))
        with mock.patch.object(openrgb_dev.subprocess, "run", fake_run), \
                mock.patch.object(openrgb_dev, "openrgb_running", lambda: False):
            self.p.kill()
        self.assertEqual(self.service.calls, [("openrgb_stop",), ("taskkill",)])

    def test_kill_without_the_service_is_as_before(self):
        self.service.running = False
        with mock.patch.object(openrgb_dev.subprocess, "run") as run, \
                mock.patch.object(openrgb_dev, "openrgb_running", lambda: False):
            self.p.kill()
        self.assertEqual(self.service.calls, [])
        run.assert_called_once()


# ---- updates ------------------------------------------------------------------------------------

class CanInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = FakeService().install(self)
        frozen = mock.patch.object(updater, "FROZEN", True)
        frozen.start()
        self.addCleanup(frozen.stop)
        self.closed = Path(self.tmp.name) / "no" / "such" / "folder"      # (can't be written to)

    def test_a_folder_it_can_write_to_needs_no_service(self):
        self.service.running = False
        self.assertTrue(updater.can_install(Path(self.tmp.name)))

    def test_a_folder_it_cannot_write_to_needs_the_service(self):
        self.assertTrue(updater.can_install(self.closed))
        self.service.running = False
        self.assertFalse(updater.can_install(self.closed))

    def test_a_source_checkout_never_can(self):
        with mock.patch.object(updater, "FROZEN", False):
            self.assertFalse(updater.can_install(Path(self.tmp.name)))
            self.assertFalse(updater.can_install(self.closed))

    def test_the_service_does_the_install_only_when_the_folder_is_closed(self):
        with mock.patch.object(updater, "INSTALL_DIR", self.closed):
            self.assertTrue(updater.via_service())
            self.service.running = False
            self.assertFalse(updater.via_service())
        with mock.patch.object(updater, "INSTALL_DIR", Path(self.tmp.name)):
            self.assertFalse(updater.via_service())            # (open: the app does it itself, as always)


class ThroughTheService(tau.Base):
    """The download of an app in a closed folder: kept as a zip with its signature, installed by the service."""

    def setUp(self):
        super().setUp()
        self.service = FakeService().install(self)
        p = mock.patch.object(updater, "via_service", lambda: True)
        p.start()
        self.addCleanup(p.stop)

    def keep(self):
        zip_path = self.updater.prepare()
        return zip_path

    def test_the_zip_and_its_signature_are_kept_and_nothing_is_unpacked(self):
        zip_path = self.keep()
        folder = self.root / "update"
        self.assertEqual(zip_path, folder / self.net.name)
        self.assertEqual(zip_path.read_bytes(), self.net.zip)
        self.assertEqual(updater.sig_file(zip_path), folder / (self.net.name + ".sig"))
        sig = self.net.sig if isinstance(self.net.sig, bytes) else self.net.sig.encode()
        self.assertEqual(updater.sig_file(zip_path).read_bytes(), sig)         # (as downloaded, for the service to check itself)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted([self.net.name, self.net.name + ".sig", "ready.json"]))

    def test_it_is_ready_to_install(self):
        zip_path = self.keep()
        ready = updater.ready_update()
        self.assertEqual((ready["version"], ready["exe"]), (tau.NEW, zip_path))
        self.assertEqual(self.updater.describe()["ready"], tau.NEW)

    def test_a_zip_without_its_signature_is_not_ready(self):
        updater.sig_file(self.keep()).unlink()
        self.assertIsNone(updater.ready_update())

    def test_a_download_that_does_not_match_its_signature_leaves_nothing(self):
        self.net.zip = bytes(len(self.net.zip))               # (the size the signature names, other bytes)
        with self.assertRaises(ValueError):
            self.updater.prepare()
        self.assertEqual(list((self.root / "update").glob("*")), [])
        self.assertIsNone(updater.ready_update())

    def test_a_zip_that_is_not_a_zip_leaves_nothing(self):
        data = b"this is not a zip file at all"
        self.net.zip = data
        self.net.sig = self.net.sign(data=data)
        self.net.release["assets"][0].update(size=len(data), digest="sha256:" + hashlib.sha256(data).hexdigest())
        with self.assertRaises(ValueError):
            self.updater.prepare()
        self.assertEqual(list((self.root / "update").glob("*")), [])

    def test_update_now_hands_the_zip_to_the_service_and_quits(self):
        self.updater.start(show_window=True)
        self.settle()
        zip_path = updater.ready_update()["exe"]
        self.assertEqual(self.service.calls, [("install_update", zip_path, updater.sig_file(zip_path), "window")])
        self.popen.assert_not_called()                          # (no new exe is started from here)
        self.assertEqual(self.quit_calls, 1)
        self.assertEqual(self.updater.state, "installing")

    def test_what_comes_after_the_update(self):
        zip_path = self.keep()
        for kwargs, then in (({"show_window": True}, "window"), ({"show_window": False}, "minimized"),
                             ({"show_window": False, "stay_closed": True}, "closed"),
                             ({"show_window": True, "stay_closed": True}, "closed")):
            with self.subTest(then):
                self.service.calls.clear()
                self.updater.launch_install(zip_path, **kwargs)
                self.assertEqual(self.service.calls[0][3], then)

    def test_a_service_that_refuses_fails_the_update_in_the_usual_way(self):
        self.service.refuse = True
        self.service.error = "The signature isn't valid."
        self.updater.start(show_window=True)
        self.settle()
        self.assertEqual(self.updater.state, "failed")
        self.assertEqual(self.updater.message, "The update didn't work: The signature isn't valid. Your Glowstage is unchanged.")
        self.assertEqual(self.quit_calls, 0)                    # (nothing was installed: the app stays open)
        self.popen.assert_not_called()

    def test_automatic_install_when_quitting(self):
        self.switch_on()
        self.writable = True        # (what can_install says; the install itself goes through the service)
        self.assertEqual(self.auto.tick(), "download")
        self.settle()
        self.assertTrue(self.auto.install_on_quit())
        zip_path = updater.ready_update()["exe"]
        self.assertEqual(self.service.calls, [("install_update", zip_path, updater.sig_file(zip_path), "closed")])

    def test_automatic_install_at_the_start(self):
        self.switch_on()
        self.assertEqual(self.auto.tick(), "download")
        self.settle()
        self.assertTrue(self.auto.install_at_start(show_window=False))
        self.assertEqual(self.service.calls[0][3], "minimized")

    def test_a_service_that_refuses_an_automatic_install_does_not_break_the_quit(self):
        self.switch_on()
        self.assertEqual(self.auto.tick(), "download")
        self.settle()
        self.service.refuse = True
        self.assertFalse(self.auto.install_on_quit())
        self.assertFalse(self.auto.install_at_start(show_window=True))

    def test_the_clean_up_keeps_the_waiting_zip_and_its_signature_and_drops_the_rest(self):
        zip_path = self.keep()
        folder = self.root / "update"
        (folder / "Glowstage-0.1.0-windows.zip").write_bytes(b"old")
        (folder / "Glowstage-0.1.0-windows.zip.sig").write_text("old")
        (folder / "0.1.0").mkdir()
        with mock.patch.object(updater.sys, "executable", str(self.root / "app" / "Glowstage.exe")):
            updater.clean_up()
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted([zip_path.name, zip_path.name + ".sig", "ready.json"]))
        self.assertEqual(updater.ready_update()["version"], tau.NEW)

    def test_the_clean_up_drops_a_leftover_zip_when_the_download_is_unpacked(self):
        with mock.patch.object(updater, "via_service", lambda: False):
            self.updater.prepare()
        folder = self.root / "update"
        (folder / "left.zip").write_bytes(b"x")
        (folder / "left.zip.sig").write_text("x")
        with mock.patch.object(updater.sys, "executable", str(self.root / "app" / "Glowstage.exe")):
            updater.clean_up()
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted([tau.NEW, "ready.json"]))

    def test_the_clean_up_drops_everything_once_the_update_is_in(self):
        self.keep()
        with mock.patch.object(updater, "VERSION", tau.NEW), \
                mock.patch.object(updater.sys, "executable", str(self.root / "app" / "Glowstage.exe")):
            updater.clean_up()
        self.assertFalse((self.root / "update").exists())


class WithoutTheService(tau.Base):
    def test_a_closed_folder_without_the_service_never_downloads_a_zip_to_keep(self):
        """as before: the download is unpacked, and a copy that can't be installed doesn't update at all"""
        self.updater.prepare()
        self.assertEqual(sorted(p.name for p in (self.root / "update").iterdir()), sorted([tau.NEW, "ready.json"]))


# ---- the Start menu entry -----------------------------------------------------------------------

class StartMenu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lnk = self.root / "Programs" / "Glowstage.lnk"
        self.lnk.parent.mkdir()
        self.lnk.write_bytes(b"L")
        self.asked: list[list] = []
        self.target = r"C:\Users\x\Downloads\Glowstage\Glowstage.exe"

    def fake_run(self, args, **kwargs):          # (what PowerShell would have said the shortcut points to)
        self.asked.append(args)
        return subprocess.CompletedProcess(args, self.code, stdout=self.target + "\r\n", stderr="")

    code = 0

    def drop(self):
        return winutil.drop_old_shortcut(self.lnk, here=r"C:\Program Files\Glowstage\Glowstage.exe", run=self.fake_run)

    def test_the_zip_versions_entry_goes(self):
        self.assertTrue(self.drop())
        self.assertFalse(self.lnk.exists())

    def test_an_entry_that_points_to_this_app_stays(self):
        self.target = r"C:\Program Files\Glowstage\Glowstage.exe"
        self.assertFalse(self.drop())
        self.assertTrue(self.lnk.exists())

    def test_an_entry_that_points_to_something_else_stays(self):
        self.target = r"C:\Tools\Other.exe"
        self.assertFalse(self.drop())
        self.assertTrue(self.lnk.exists())

    def test_an_entry_nobody_could_read_stays(self):
        self.code = 1
        self.assertFalse(self.drop())
        self.assertTrue(self.lnk.exists())

    def test_powershell_missing_changes_nothing(self):
        def broken(*a, **k):
            raise FileNotFoundError("no powershell")
        self.assertFalse(winutil.drop_old_shortcut(self.lnk, run=broken))
        self.assertTrue(self.lnk.exists())

    def test_no_entry_no_question(self):
        self.lnk.unlink()
        self.assertFalse(self.drop())
        self.assertEqual(self.asked, [])

    def test_the_path_goes_in_the_environment_not_in_the_command(self):
        self.drop()
        self.assertNotIn(str(self.lnk), " ".join(self.asked[0]))

    def test_from_the_setup_nothing_is_made_and_the_old_entry_is_dropped(self):
        with mock.patch.object(winutil, "SETUP_INSTALLED", True), \
                mock.patch.object(winutil, "make_shortcut") as make, \
                mock.patch.object(winutil, "drop_old_shortcut") as drop:
            winutil.ensure_shortcut()
        make.assert_not_called()
        drop.assert_called_once_with()

    def test_the_zip_version_still_makes_its_own_entry(self):
        with mock.patch.object(winutil, "SETUP_INSTALLED", False), mock.patch.object(winutil, "FROZEN", True), \
                mock.patch.object(winutil, "START_MENU", self.root / "Programs"), \
                mock.patch.object(winutil, "APP_DIR", self.root / "app"), \
                mock.patch.object(winutil, "make_shortcut", return_value=True) as make, \
                mock.patch.object(winutil, "drop_old_shortcut") as drop:
            (self.root / "app").mkdir()
            self.lnk.unlink()
            winutil.ensure_shortcut()
        make.assert_called_once_with()
        drop.assert_not_called()
        self.assertTrue((self.root / "app" / "shortcut.txt").exists())

    def test_a_source_checkout_or_the_zip_is_not_set_up(self):
        self.assertFalse(paths.SETUP_INSTALLED)                 # (this test runs from the source)


# ---- quitting, hello, and the crash exit code -----------------------------------------------------

class TheApp(unittest.TestCase):
    def setUp(self):
        self.service = FakeService().install(self)
        self.hellos = self.service.helloed
        frozen = mock.patch.object(app_module, "FROZEN", True)
        frozen.start()
        self.addCleanup(frozen.stop)
        self.app = app_module.App.__new__(app_module.App)
        self.app._quitting = False
        self.app._said_bye = False
        self.app._windows_shutdown = False
        self.app.window = None

    def test_quitting_says_bye_once(self):
        self.app.quit()
        self.app.quit()
        self.assertEqual([c for c in self.service.calls if c[0] == "bye"], [("bye",)])

    def test_quitting_for_an_update_is_a_quit(self):
        up = app_module.Updater(lambda: None, self.app.quit)
        up.quit_app()
        self.assertEqual(self.service.calls, [("bye",)])

    def test_the_window_closing_for_good_says_bye_too(self):
        self.app._say_bye()
        self.assertEqual(self.service.calls, [("bye",)])

    def test_windows_shutting_down_says_bye(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app.config = mock.MagicMock()
        self.app.config.__getitem__.return_value = {"pc_lights_off_at_shutdown": False, "room_lights_off_at_shutdown": False}
        self.app.manager = mock.MagicMock()
        with mock.patch.object(app_module, "APP_DIR", Path(tmp.name)):
            self.app._on_windows_shutdown()
        self.assertEqual(self.service.calls, [("bye",)])
        self.assertTrue(self.app._quitting)

    def test_a_shutdown_that_was_called_off_watches_again(self):
        self.app.manager = mock.MagicMock()
        self.app._say_bye()
        self.app._on_shutdown_cancelled()
        self.assertTrue(self.hellos.wait(5))
        self.assertFalse(self.app._said_bye)
        self.app._say_bye()                                     # (and a later quit is told again)
        self.assertEqual([c[0] for c in self.service.calls], ["bye", "hello", "bye"])

    def test_no_service_no_word(self):
        self.service.running = False
        self.app.quit()
        self.assertEqual(self.service.calls, [])

    def test_a_copy_that_is_not_the_built_app_never_asks(self):
        with mock.patch.object(app_module, "FROZEN", False):
            self.app.quit()
            self.app._say_hello()
        self.assertEqual(self.service.calls, [])

    def test_hello_comes_from_its_own_thread(self):
        self.app._say_hello()
        self.assertTrue(self.hellos.wait(5))
        self.assertEqual(self.service.calls, [("hello",)])
        self.assertIsNot(self.service.threads["hello"], threading.current_thread())

    def test_bye_is_said_from_a_thread_that_is_waited_for_only_a_moment(self):
        self.app.quit()
        self.assertIsNot(self.service.threads["bye"], threading.current_thread())      # (a slow service can't hold the quit up for ever)


class TheCrashExitCode(unittest.TestCase):
    def run_main(self, run):
        class FakeApp:
            def __init__(self, *a, **k):
                pass

            def run_command(self, command):
                pass

        FakeApp.run = run
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hooks = sys.excepthook, threading.excepthook
        self.addCleanup(lambda: (setattr(sys, "excepthook", hooks[0]), setattr(threading, "excepthook", hooks[1])))
        with contextlib.ExitStack() as stack:
            for p in (mock.patch.object(app_module, "APP_DIR", Path(tmp.name)),
                      mock.patch.object(app_module.logging, "basicConfig"),
                      mock.patch.object(app_module, "RotatingFileHandler", lambda *a, **k: logging.NullHandler()),     # (no log file is opened)
                      mock.patch.object(app_module.webfix, "enable_crash_log"),
                      mock.patch.object(app_module.webfix, "install"),
                      mock.patch.object(app_module.winutil, "claim_single_instance", return_value=True),
                      mock.patch.object(app_module.winutil, "migrate_legacy"),
                      mock.patch.object(app_module.winutil, "ensure_shortcut"),
                      mock.patch.object(updater, "clean_up"),
                      mock.patch.object(app_module, "App", FakeApp),
                      mock.patch.object(app_module.commandline, "CommandBox"),
                      mock.patch.object(sys, "argv", ["glowstage"])):
                stack.enter_context(p)
            with self.assertLogs(app_module.log) as logged:
                try:
                    app_module.main()
                except SystemExit as e:
                    return e.code, logged.output
        return None, logged.output

    def test_an_error_the_app_cannot_survive_exits_with_the_code_the_service_looks_for(self):
        def crash(self):
            raise RuntimeError("boom")
        code, logged = self.run_main(crash)
        self.assertEqual(code, paths.CRASH_EXIT_CODE)
        self.assertEqual(paths.CRASH_EXIT_CODE, 70)
        self.assertTrue(any("stopped because of an error" in line for line in logged))

    def test_a_normal_close_is_not_a_crash(self):
        code, _ = self.run_main(lambda self: None)
        self.assertIsNone(code)


# ---- what the window and the report say ---------------------------------------------------------------

class Reporting(unittest.TestCase):
    def test_the_report_says_where_the_service_is(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = FakeApp(tmp.name)
        self.addCleanup(app.manager._stop.set)
        for state, words in (({"installed": True, "running": True}, "Service: running"),
                             ({"installed": True, "running": False}, "Service: not running"),
                             ({"installed": False, "running": False}, "Service: not installed")):
            with self.subTest(words), mock.patch.object(servicelink, "describe", lambda state=state: state):
                lines = diagnostics.report(app).splitlines()
                self.assertIn(words, lines)



class WindowState(unittest.TestCase):
    """What the window is told, through the real Api (built the way test_api_inputs builds it)."""
    stubs, build = test_api_inputs.ApiInputs.stubs, test_api_inputs.ApiInputs.build

    def test_the_window_is_told_whether_the_app_is_from_the_setup_and_whether_the_service_runs(self):
        for setup, state in ((True, {"installed": True, "running": True}), (True, {"installed": True, "running": False}),
                             (False, {"installed": False, "running": False})):
            with self.subTest(setup=setup, state=state), contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(api_module, "SETUP_INSTALLED", setup))
                stack.enter_context(mock.patch.object(servicelink, "describe", lambda state=state: state))
                for p in self.stubs():
                    stack.enter_context(p)
                app, _ = self.build()
                self.assertEqual(api_module.Api(app).get_state()["result"]["service"], {"setup": setup, **state})


class SetupLine(unittest.TestCase):
    """The lines under "New versions" in Setup → App (glowstage/ui/setup.js, run with Node)."""

    @staticmethod
    def rows(service, can=True, auto=False):
        out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"case": "serviceLine", "service": service, "can": can, "auto": auto}),
                             capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
        return json.loads(out)

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_running(self):
        r = self.rows({"setup": True, "installed": True, "running": True})
        self.assertEqual(r["service"], ["Glowstage Service is running It starts OpenRGB as administrator, installs updates and restarts Glowstage if it stops."])
        self.assertEqual(r["buttons"], [])

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_not_running(self):
        r = self.rows({"setup": True, "installed": True, "running": False}, can=False)
        self.assertEqual(r["service"], ["Glowstage Service isn't running Updates can't install by themselves and OpenRGB can't start as administrator without asking."])
        self.assertEqual(r["buttons"], ["Restart Glowstage Service"])

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_nothing_about_a_service_for_the_zip_or_the_source(self):
        for service in ({"setup": False, "installed": False, "running": False}, {}, None):
            with self.subTest(service):
                self.assertEqual(self.rows(service)["service"], [])

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_the_other_lines_are_where_they_were(self):
        r = self.rows({"setup": False}, can=False)
        self.assertEqual(len(r["hints"]), 1)
        self.assertIn("can't update itself", r["hints"][0])
        self.assertEqual(self.rows({"setup": False}, can=True, auto=True)["hints"], [])     # (when it goes in is said in the row)
        self.assertEqual(self.rows({"setup": False}, can=True, auto=False)["hints"], [])

    def test_the_page_redraws_when_the_service_starts_or_stops(self):
        src = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
        self.assertIn('service: ["setup", "installed", "running", "reachable"]', src)

    def test_the_mock_has_both_flags(self):
        src = (ROOT / "glowstage" / "ui" / "mock.js").read_text(encoding="utf-8")
        self.assertIn("[?&]service(&|=|$)", src)
        self.assertIn("service=stopped", src)


if __name__ == "__main__":
    unittest.main()
