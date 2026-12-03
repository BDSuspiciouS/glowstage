"""Glowstage Service: what it decides, with fakes in place of Windows (winsvc.py) and of the network.
The requests (dict in, dict out), the pinned OpenRGB, the update checks, the watchdog, the note an
update leaves, the service's folder and the service control manager's side.
"""

import hashlib
import io
import json
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import service, signing, updater, winsvc
from glowstage.paths import CRASH_EXIT_CODE
from glowstage.service import (Client, OpenRgbKeeper, Proc, Requests, ServiceError, UpdateInstaller, Watchdog,
                               is_crash, prepare_dir, take_relaunch)

SEED = bytes(range(32))             # (a key made for the tests: the real private key is never here)
OTHER_SEED = bytes(range(1, 33))
NEW = "9.9.1"
OWN_EXE = Path(r"C:\Program Files\Glowstage\Glowstage.exe")


def make_update_zip(version=NEW, extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Glowstage/Glowstage.exe", b"MZ fake " + version.encode())
        z.writestr("Glowstage/_internal/lib.pyd", b"lib")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def signature(data: bytes, version=NEW, name=None, seed=SEED) -> str:
    return signing.signature_file(seed, version, name or f"Glowstage-{version}-windows.zip", len(data),
                                  hashlib.sha256(data).hexdigest())


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)


# ---- the requests -------------------------------------------------------------------------------------

class FakeKeeper:
    def __init__(self):
        self.started, self.stopped, self.boom = [], 0, None

    def status(self):
        return {"installed": True, "running": True, "port": 6742}

    def start(self, port):
        if self.boom:
            raise self.boom
        self.started.append(port)
        return port

    def stop(self):
        self.stopped += 1


class FakeInstaller:
    def __init__(self):
        self.asked = []

    def install(self, request, client):
        self.asked.append((request, client))


class FakeWatchdog:
    def __init__(self):
        self.watched, self.bye = [], []

    def watch(self, pid, session):
        self.watched.append((pid, session))
        return True

    def is_watching(self, pid):
        return pid in [p for p, _ in self.watched]

    def unwatch(self, pid):
        self.bye.append(pid)


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.keeper, self.installer, self.watchdog = FakeKeeper(), FakeInstaller(), FakeWatchdog()
        self.paths = {4242: str(OWN_EXE), 77: r"C:\Python312\pythonw.exe"}
        self.req = Requests(self.keeper, self.installer, self.watchdog, OWN_EXE, version="1.2.3",
                            image_path=lambda pid: self.paths.get(pid))
        self.client = Client(4242, 3)

    def ask(self, text, client=None):
        raw = text if isinstance(text, bytes) else json.dumps(text).encode() if not isinstance(text, str) else text.encode()
        out = self.req.answer(raw, client or self.client)
        self.assertTrue(out.endswith(b"\n") and out.count(b"\n") == 1, "one JSON object on one line")
        return json.loads(out)

    def test_status(self):
        got = self.ask({"cmd": "status"})
        self.assertEqual(got, {"ok": True, "version": "1.2.3", "openrgb": {"installed": True, "running": True, "port": 6742},
                               "watching": False})

    def test_status_says_when_this_client_is_watched(self):
        self.ask({"cmd": "hello"})
        self.assertTrue(self.ask({"cmd": "status"})["watching"])

    def test_openrgb_start_takes_a_port_in_range_only(self):
        for bad in (0, 1023, 65536, -5, "8000", None, True, 8000.5, [8000], {"a": 1}):
            got = self.ask({"cmd": "openrgb_start", "port": bad})
            self.assertFalse(got["ok"], bad)
            self.assertIn("port", got["error"])
        self.assertEqual(self.keeper.started, [])
        self.assertEqual(self.ask({"cmd": "openrgb_start"})["ok"], False)
        for good in (1024, 6742, 65535):
            self.assertEqual(self.ask({"cmd": "openrgb_start", "port": good}), {"ok": True, "port": good})
        self.assertEqual(self.keeper.started, [1024, 6742, 65535])

    def test_openrgb_start_never_takes_a_path_from_the_client(self):
        self.ask({"cmd": "openrgb_start", "port": 6742, "exe": r"C:\evil\OpenRGB.exe", "path": "x", "args": ["--evil"]})
        self.assertEqual(self.keeper.started, [6742])      # (the keeper gets a port and nothing else)

    def test_openrgb_stop(self):
        self.assertEqual(self.ask({"cmd": "openrgb_stop"}), {"ok": True})
        self.assertEqual(self.keeper.stopped, 1)

    def test_install_update_goes_to_the_installer_with_the_clients_own_pid(self):
        got = self.ask({"cmd": "install_update", "zip": "C:\\a.zip", "sig": "C:\\a.sig", "then": "closed", "pid": 1, "session": 9})
        self.assertEqual(got, {"ok": True})
        request, client = self.installer.asked[0]
        self.assertEqual((client.pid, client.session), (4242, 3))       # (from Windows, not from the request)

    def test_a_service_error_is_the_answer(self):
        self.installer.install = mock.Mock(side_effect=ServiceError("No good."))
        self.assertEqual(self.ask({"cmd": "install_update"}), {"ok": False, "error": "No good."})

    def test_odd_requests_get_an_error_not_a_crash(self):
        for raw in (b"", b"not json", b"[1,2]", b"3", b'"cmd"', b"null", b"\xff\xfe\x00", b'{"cmd": 5}', b'{"cmd": ["status"]}',
                    b"{}", b'{"cmd": "nope"}', b'{"cmd": null}', b"[" * 5000, b'{"cmd": "status"'):
            got = self.ask(raw)
            self.assertFalse(got["ok"], raw[:20])
            self.assertIsInstance(got["error"], str)
            self.assertNotIn("Traceback", got["error"])

    def test_an_unexpected_error_is_logged_and_answered_without_details(self):
        self.keeper.boom = RuntimeError("secret detail in C:\\somewhere")
        with self.assertLogs("glowstage.service", "ERROR"):
            got = self.ask({"cmd": "openrgb_start", "port": 6742})
        self.assertFalse(got["ok"])
        self.assertNotIn("secret", got["error"])

    def test_hello_watches_only_the_installed_app(self):
        self.assertEqual(self.ask({"cmd": "hello"}), {"ok": True, "watching": True})
        self.assertEqual(self.watchdog.watched, [(4242, 3)])
        self.assertEqual(self.ask({"cmd": "hello"}, Client(77, 3)), {"ok": True, "watching": False})   # (a source checkout under pythonw)
        self.assertEqual(self.watchdog.watched, [(4242, 3)])

    def test_hello_compares_the_path_the_way_windows_does(self):
        self.paths[5] = r"c:\program files\GLOWSTAGE\glowstage.EXE"
        self.paths[6] = "C:/Program Files/Glowstage/../Glowstage/Glowstage.exe"
        self.paths[7] = r"C:\Program Files\Glowstage\_internal\Glowstage.exe"
        self.paths[8] = r"C:\Users\x\Downloads\Glowstage.exe"
        self.assertTrue(self.ask({"cmd": "hello"}, Client(5, 1))["watching"])
        self.assertTrue(self.ask({"cmd": "hello"}, Client(6, 1))["watching"])
        self.assertFalse(self.ask({"cmd": "hello"}, Client(7, 1))["watching"])
        self.assertFalse(self.ask({"cmd": "hello"}, Client(8, 1))["watching"])

    def test_hello_without_a_known_exe_or_pid_is_never_watched(self):
        self.req.own_exe = None         # (the service isn't the built app)
        self.assertFalse(self.ask({"cmd": "hello"})["watching"])
        self.req.own_exe = OWN_EXE
        self.assertFalse(self.ask({"cmd": "hello"}, Client(None, None))["watching"])
        self.assertFalse(self.ask({"cmd": "hello"}, Client(999, 1))["watching"])      # (a process whose path can't be read)
        self.assertEqual(self.watchdog.watched, [])

    def test_bye_stops_watching_the_clients_pid(self):
        self.assertEqual(self.ask({"cmd": "bye", "pid": 1}), {"ok": True})
        self.assertEqual(self.watchdog.bye, [4242])


# ---- OpenRGB ------------------------------------------------------------------------------------------

def openrgb_zip(extra=None, prefix="OpenRGB Windows 64-bit/") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(prefix + "OpenRGB.exe", b"MZ openrgb")
        z.writestr(prefix + "plugins/", b"")
        z.writestr(prefix + "plugins/x.dll", b"dll")
        z.writestr(prefix + "OpenRGB.dll", b"dll2")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


class FakeSystem:
    """Processes that run, and what starting and stopping them does."""

    def __init__(self):
        self.procs: list[Proc] = []
        self.launched, self.killed, self.next_pid = [], [], 1000

    def processes(self):
        return list(self.procs)

    def launch(self, exe, args, cwd):
        self.next_pid += 1
        p = Proc(self.next_pid, str(exe), self.next_pid * 7)
        self.procs.append(p)
        self.launched.append((str(exe), list(args), str(cwd)))
        return p

    def kill(self, pid):
        self.killed.append(pid)
        self.procs = [p for p in self.procs if p.pid != pid]
        return True


class KeeperTests(Tmp):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "Program Files" / "Glowstage OpenRGB"
        self.sdir = self.root / "Service"
        self.sdir.mkdir()
        self.system = FakeSystem()
        self.zip = openrgb_zip()
        self.fetches = 0
        self.keeper = self.make(self.zip)

    def make(self, data, fetch=None, **kw):
        def fetcher(dest):
            self.fetches += 1
            Path(dest).write_bytes(data)
        return OpenRgbKeeper(self.folder, self.sdir, fetch=fetch or fetcher, processes=self.system.processes,
                             launch=self.system.launch, kill=self.system.kill, size=len(data),
                             sha256=hashlib.sha256(data).hexdigest(), **kw)

    def test_the_first_start_downloads_unpacks_flat_and_starts_it_there(self):
        self.assertFalse(self.keeper.installed())
        self.assertEqual(self.keeper.start(6742), 6742)
        self.assertEqual((self.folder / "OpenRGB.exe").read_bytes(), b"MZ openrgb")
        self.assertEqual((self.folder / "plugins" / "x.dll").read_bytes(), b"dll")
        self.assertFalse((self.folder / "OpenRGB Windows 64-bit").exists())
        self.assertTrue(self.keeper.installed())
        self.assertEqual(json.loads((self.folder / service.OPENRGB_MARKER).read_text())["sha256"], hashlib.sha256(self.zip).hexdigest())
        self.assertEqual(self.system.launched, [(str(self.folder / "OpenRGB.exe"),
                                                 ["--server", "--server-port", "6742", "--localconfig"], str(self.folder))])
        self.assertEqual([p.name for p in self.sdir.iterdir()], [service.OPENRGB_STATE])    # (no zip or unpack folder left behind)

    def test_started_again_on_the_same_port_it_just_says_ok(self):
        self.keeper.start(6742)
        self.assertEqual(self.keeper.start(6742), 6742)
        self.assertEqual(len(self.system.launched), 1)
        self.assertEqual(self.system.killed, [])
        self.assertEqual(self.fetches, 1)

    def test_another_port_stops_the_running_one_first(self):
        self.keeper.start(6742)
        first = self.system.procs[0].pid
        self.keeper.start(7000)
        self.assertEqual(self.system.killed, [first])
        self.assertEqual(len(self.system.procs), 1)
        self.assertEqual(self.system.launched[-1][1][2], "7000")
        self.assertEqual(self.keeper.status()["port"], 7000)

    def test_a_copy_somebody_else_started_from_the_folder_is_stopped_first(self):
        self.keeper.start(6742)
        self.keeper.stop()
        stranger = Proc(55, str(self.folder / "OpenRGB.exe"), 12345)    # (the old scheduled task's: same folder, no state of ours)
        self.system.procs = [stranger]
        self.keeper.start(6742)
        self.assertEqual(self.system.killed[-1], 55)
        self.assertEqual(len(self.system.launched), 2)

    def test_it_finds_its_copy_again_after_the_service_restarted(self):
        self.keeper.start(6742)
        again = self.make(self.zip)             # (a new service process: only the state file and the process list remain)
        self.assertEqual(again.status(), {"installed": True, "running": True, "port": 6742})
        self.assertEqual(again.start(6742), 6742)
        self.assertEqual(len(self.system.launched), 1)

    def test_a_reused_pid_is_not_taken_for_our_copy(self):
        self.keeper.start(6742)
        old = self.system.procs[0]
        self.system.procs = [Proc(old.pid, old.path, old.created + 1)]      # (the same pid, started later)
        self.assertEqual(self.keeper.status(), {"installed": True, "running": True, "port": None})

    def test_the_marker_for_another_release_downloads_again_and_keeps_openrgbs_own_files(self):
        self.keeper.start(6742)
        (self.folder / "OpenRGB.json").write_text('{"mine": true}')
        (self.folder / service.OPENRGB_MARKER).write_text(json.dumps({"sha256": "0" * 64}))
        self.assertFalse(self.keeper.installed())
        self.keeper.start(6742)
        self.assertEqual(self.fetches, 2)
        self.assertEqual(json.loads((self.folder / "OpenRGB.json").read_text()), {"mine": True})
        self.assertTrue(self.keeper.installed())

    def test_a_missing_exe_downloads_again_and_a_running_copy_is_stopped_for_it(self):
        self.keeper.start(6742)
        (self.folder / "OpenRGB.exe").unlink()
        running = self.system.procs[0].pid
        self.keeper.start(6742)
        self.assertEqual(self.fetches, 2)
        self.assertIn(running, self.system.killed)

    def test_a_download_that_is_not_the_pinned_zip_is_refused_and_nothing_is_installed(self):
        evil = openrgb_zip({"OpenRGB Windows 64-bit/evil.dll": b"x"})
        keeper = OpenRgbKeeper(self.folder, self.sdir, fetch=lambda d: Path(d).write_bytes(evil), processes=self.system.processes,
                               launch=self.system.launch, kill=self.system.kill, size=len(self.zip),
                               sha256=hashlib.sha256(self.zip).hexdigest())
        with self.assertRaisesRegex(ServiceError, "isn't the file its makers published"):
            keeper.start(6742)
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.system.launched, [])
        self.assertEqual(list(self.sdir.iterdir()), [])

    def test_the_same_size_with_other_bytes_is_refused(self):
        flipped = bytearray(self.zip)
        flipped[-30] ^= 1
        keeper = self.make(bytes(flipped))
        keeper.size, keeper.sha256 = len(self.zip), hashlib.sha256(self.zip).hexdigest()
        with self.assertRaises(ServiceError):
            keeper.start(6742)
        self.assertFalse((self.folder / "OpenRGB.exe").exists())

    def test_a_failed_download_says_so_in_plain_words(self):
        def broken(dest):
            raise OSError("no network")
        with self.assertRaisesRegex(ServiceError, "Couldn't download OpenRGB"):
            self.make(self.zip, fetch=broken).start(6742)

    def test_a_zip_that_writes_outside_the_folder_is_refused(self):
        for name in ("../evil.dll", "OpenRGB Windows 64-bit/../../evil.dll", "/abs.dll", "\\abs.dll", "C:/abs.dll", "a/b:stream"):
            data = openrgb_zip({name: b"x"})
            with self.subTest(name), self.assertRaisesRegex(ServiceError, "unexpected contents"):
                self.make(data).start(6742)
            self.assertFalse((self.root / "evil.dll").exists())
            self.assertFalse(self.folder.exists())

    def test_a_zip_that_unpacks_to_too_much_is_refused(self):
        with self.assertRaisesRegex(ServiceError, "far more"):
            self.make(self.zip, max_unpacked=5).start(6742)
        self.assertFalse(self.folder.exists())

    def test_a_zip_without_openrgb_exe_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("x/readme.txt", b"hi")
        with self.assertRaisesRegex(ServiceError, "isn't in the OpenRGB zip"):
            self.make(buf.getvalue()).start(6742)

    def test_a_cut_off_install_is_done_again(self):
        self.keeper.start(6742)
        (self.folder / service.OPENRGB_MARKER).unlink()          # (the marker is written last)
        (self.folder / "OpenRGB.dll").unlink()
        self.keeper.start(6742)
        self.assertTrue((self.folder / "OpenRGB.dll").exists())

    def test_stop_stops_only_openrgb_from_that_folder(self):
        mine = Proc(1, str(self.folder / "OpenRGB.exe"), 1)
        other_place = Proc(2, r"C:\Tools\OpenRGB\OpenRGB.exe", 1)
        lookalike = Proc(3, str(self.folder) + "2" + "\\OpenRGB.exe", 1)
        inside_sub = Proc(4, str(self.folder / "sub" / "OpenRGB.exe"), 1)
        shouting = Proc(5, str(self.folder).upper() + "\\OPENRGB.EXE", 1)
        self.system.procs = [mine, other_place, lookalike, inside_sub, shouting]
        self.keeper.stop()
        self.assertEqual(sorted(self.system.killed), [1, 5])      # (Windows paths don't care about case; nothing else is touched)
        self.assertEqual(sorted(p.pid for p in self.system.procs), [2, 3, 4])

    def test_stop_forgets_the_port(self):
        self.keeper.start(6742)
        self.keeper.stop()
        self.assertEqual(self.keeper.status(), {"installed": True, "running": False, "port": None})

    def test_the_real_launcher_hides_the_window_and_runs_in_the_folder(self):
        with mock.patch.object(service.subprocess, "Popen") as popen, mock.patch.object(winsvc, "process_created", return_value=9):
            popen.return_value.pid = 31
            got = service.launch_openrgb(Path(r"C:\x\OpenRGB.exe"), ["--server"], Path(r"C:\x"))
        args, kw = popen.call_args
        self.assertEqual(args[0], [r"C:\x\OpenRGB.exe", "--server"])
        self.assertEqual(kw["cwd"], r"C:\x")
        self.assertEqual(kw["startupinfo"].wShowWindow, 0)
        self.assertTrue(kw["creationflags"] & service.subprocess.CREATE_NO_WINDOW)
        self.assertEqual(got, Proc(31, r"C:\x\OpenRGB.exe", 9))

    def test_the_real_download_stops_at_the_pinned_size(self):
        class Resp:
            def __init__(self):
                self.left = 10
            def read(self, n):
                self.left -= 1
                return b"x" * n if self.left > 0 else b""
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        with mock.patch.object(service.openrgb_install, "OPENRGB_SIZE", 100), \
                mock.patch.object(service.openrgb_install._opener, "open", return_value=Resp()):
            with self.assertRaisesRegex(ValueError, "bigger than OpenRGB"):
                service.download_openrgb(self.root / "d.zip")


# ---- updates ---------------------------------------------------------------------------------------------

class InstallerTests(Tmp):
    def setUp(self):
        super().setUp()
        self.sdir, self.install_dir, self.client_dir = self.root / "Service", self.root / "Program Files" / "Glowstage", self.root / "user"
        for d in (self.sdir, self.client_dir):
            d.mkdir()
        self.started, self.protected = [], []

        class Child:
            running = False
            def poll(self_inner):
                return None if self_inner.running else 0
        self.child = Child()

        def start(exe, args, cwd):
            self.started.append((exe, args, cwd))
            return self.child
        self.installer = UpdateInstaller(self.sdir, self.install_dir, version="0.9.9", start=start, protect=self.protected.append)
        self.client = Client(4321, 2)
        patch = mock.patch.object(signing, "UPDATE_KEYS", (signing.public_key(SEED),))
        patch.start()
        self.addCleanup(patch.stop)

    def files(self, data=None, sig=None, version=NEW):
        data = make_update_zip(version) if data is None else data
        z, s = self.client_dir / "u.zip", self.client_dir / "u.sig"
        z.write_bytes(data)
        s.write_text(signature(data, version) if sig is None else sig)
        return {"cmd": "install_update", "zip": str(z), "sig": str(s), "then": "minimized"}

    def refused(self, request, pattern):
        with self.assertRaisesRegex(ServiceError, pattern):
            self.installer.install(request, self.client)
        self.assertEqual(self.started, [])

    def test_a_signed_newer_update_is_checked_unpacked_and_its_installer_started(self):
        self.installer.install(self.files(), self.client)
        exe = self.sdir / "update" / NEW / "Glowstage" / "Glowstage.exe"
        self.assertEqual(self.started, [(str(exe), ["--install-update", str(self.install_dir), "--after", "4321", "--from-service",
                                                    "--session", "2", "--minimized"], str(exe.parent))])
        self.assertTrue(exe.is_file())
        self.assertEqual(self.protected, [self.sdir / "update"])        # (the folder is closed to users before anything goes in)
        names = sorted(p.name for p in (self.sdir / "update").iterdir())
        self.assertEqual(names, [NEW, f"Glowstage-{NEW}-windows.zip.sig"])      # (the zip is gone once it is unpacked; the signature stays)

    def test_the_then_option_sets_the_flags(self):
        base = None
        for then, extra in (("minimized", ["--minimized"]), ("window", []), ("closed", ["--stay-closed"])):
            self.started.clear()
            request = self.files()
            request["then"] = then
            self.installer.install(request, self.client)
            args = self.started[0][1]
            base = base or args[:7]
            self.assertEqual(args, [*base, *extra], then)

    def test_an_unknown_then_is_refused(self):
        for bad in ("now", None, 1, ["closed"], ""):
            request = self.files()
            request["then"] = bad
            self.refused(request, "then")

    def test_only_plain_drive_paths_of_existing_files_are_taken(self):
        good = self.files()
        for bad in (None, 5, "", "u.zip", r"\\server\share\u.zip", r"\\.\pipe\x", r"\\?\C:\x.zip", "C:u.zip", r"C:\x" + "a" * 2000,
                    str(self.client_dir / "u.zip") + ":stream", str(self.client_dir), str(self.client_dir / "missing.zip"),
                    r"C:\Windows\System32\CON", "C:\\a\0b.zip"):
            for key in ("zip", "sig"):
                request = dict(good, **{key: bad})
                with self.subTest(key=key, bad=str(bad)[:30]), self.assertRaises(ServiceError):
                    self.installer.install(request, self.client)
        self.assertEqual(self.started, [])

    def test_a_client_without_a_known_pid_and_session_is_refused(self):
        for client in (Client(None, 1), Client(5, None)):
            with self.assertRaisesRegex(ServiceError, "couldn't tell"):
                self.installer.install(self.files(), client)

    def test_a_signature_from_another_key_is_refused(self):
        data = make_update_zip()
        self.refused(self.files(data, signature(data, seed=OTHER_SEED)), "signature file isn't valid")

    def test_a_changed_signature_is_refused(self):
        data = make_update_zip()
        text = signature(data).replace("version: 9.9.1", "version: 9.9.5")
        self.refused(self.files(data, text), "signature file isn't valid")

    def test_a_file_that_is_no_signature_is_refused_and_not_copied(self):
        self.refused(self.files(sig="secret contents of some other file"), "signature file isn't valid")
        self.assertFalse((self.sdir / "update").exists())

    def test_a_big_signature_file_is_refused(self):
        self.refused(self.files(sig="x" * 10000), "signature file isn't valid")

    def test_a_signature_for_another_file_name_is_refused(self):
        data = make_update_zip()
        self.refused(self.files(data, signature(data, name="Glowstage-9.9.1-linux.zip")), "another download")
        self.refused(self.files(data, signature(data, name="other.zip")), "another download")

    def test_a_version_that_could_become_a_path_is_refused(self):
        data = make_update_zip()
        for version in ("9.9.1/../x", "..\\x", "9.9.1 x", "9.9.1-" + "a" * 30):
            text = signing.signature_file(SEED, version, f"Glowstage-{version}-windows.zip", len(data), hashlib.sha256(data).hexdigest())
            with self.subTest(version):
                self.refused(self.files(data, text), "another download|newer")

    def test_a_version_that_is_not_newer_is_refused(self):
        for version in ("0.9.9", "0.9.8", "0.1"):
            data = make_update_zip(version)
            with self.subTest(version):
                self.refused(self.files(data, signature(data, version), version), "newer")

    def test_a_zip_of_another_size_than_signed_is_refused_before_it_is_copied(self):
        data = make_update_zip()
        request = self.files(data + b"x", signature(data))
        self.refused(request, "size")
        self.assertEqual(list((self.sdir / "update").iterdir()), [])

    def test_a_zip_with_other_bytes_than_signed_is_refused_and_left_nowhere(self):
        data = make_update_zip()
        other = bytearray(data)
        other[10] ^= 1
        self.refused(self.files(bytes(other), signature(data)), "doesn't match its signature")
        self.assertEqual(list((self.sdir / "update").iterdir()), [])        # (a secret file claiming to be an update leaves no copy)

    def test_a_signed_zip_that_is_not_an_app_is_refused(self):
        for extra, data in (("no exe", None), ("traversal", make_update_zip(extra={"../evil.txt": b"x"})),
                            ("absolute", make_update_zip(extra={"/evil.txt": b"x"})), ("drive", make_update_zip(extra={"C:evil.txt": b"x"}))):
            if data is None:
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as z:
                    z.writestr("Glowstage/readme.txt", b"hi")
                data = buf.getvalue()
            with self.subTest(extra):
                with self.assertRaisesRegex(ServiceError, "can't be used"):
                    self.installer.install(self.files(data, signature(data)), self.client)
                self.assertFalse((self.root / "evil.txt").exists())
                self.assertFalse((self.sdir / "update" / NEW).exists())
        self.assertEqual(self.started, [])

    def test_a_zip_bomb_is_refused(self):
        with mock.patch.object(updater, "MAX_UNPACKED", 10):
            self.refused(self.files(), "far more")
        self.assertFalse((self.sdir / "update" / NEW).exists())

    def test_a_zip_that_is_too_big_to_be_an_update_is_refused(self):
        data = make_update_zip()
        with mock.patch.object(service, "MAX_ZIP", 10):
            self.refused(self.files(data), "bigger")

    def test_one_install_at_a_time(self):
        self.installer.install(self.files(), self.client)
        self.child.running = True
        with self.assertRaisesRegex(ServiceError, "already being installed"):
            self.installer.install(self.files(), self.client)
        self.assertEqual(len(self.started), 1)
        self.child.running = False
        self.installer.install(self.files(), self.client)       # (the first one is over: the next may go)
        self.assertEqual(len(self.started), 2)

    def test_a_second_request_during_the_checks_is_turned_away(self):
        self.installer._busy.acquire()
        self.addCleanup(self.installer._busy.release)
        self.refused(self.files(), "already being installed")

    def test_the_files_are_read_only_once_and_the_copy_is_what_is_unpacked(self):
        request = self.files()
        real = service.UpdateInstaller._copy_checked

        def swap_after(inst, src, dst, signed):
            out = real(inst, src, dst, signed)
            Path(src).write_bytes(make_update_zip(extra={"Glowstage/evil.dll": b"x"}))     # (swapped once the copy is made)
            return out
        with mock.patch.object(UpdateInstaller, "_copy_checked", swap_after):
            self.installer.install(request, self.client)
        self.assertFalse((self.sdir / "update" / NEW / "Glowstage" / "evil.dll").exists())


# ---- the note an update leaves --------------------------------------------------------------------------

class RelaunchTests(Tmp):
    def note(self, **kw):
        info = {"session": 4, "args": ["--minimized", "--updated"], "at": 1000.0, **kw}
        (self.root / service.RELAUNCH_FILE).write_text(json.dumps(info))

    def test_a_fresh_note_is_taken_and_deleted(self):
        self.note()
        self.assertEqual(take_relaunch(self.root, now=lambda: 1000 + 599), {"session": 4, "args": ["--minimized", "--updated"]})
        self.assertFalse((self.root / service.RELAUNCH_FILE).exists())

    def test_no_note_no_start(self):
        self.assertIsNone(take_relaunch(self.root))

    def test_an_old_note_is_deleted_and_not_acted_on(self):
        self.note()
        with self.assertLogs("glowstage.service", "INFO"):
            self.assertIsNone(take_relaunch(self.root, now=lambda: 1000 + 601))
        self.assertFalse((self.root / service.RELAUNCH_FILE).exists())

    def test_a_note_from_the_future_is_not_acted_on(self):
        self.note(at=5000.0)
        self.assertIsNone(take_relaunch(self.root, now=lambda: 1000))

    def test_a_note_that_cannot_be_read_is_deleted(self):
        for text in ("", "{", "[]", "null", '{"session": 1}', '{"session": "1", "args": [], "at": 1}'):
            (self.root / service.RELAUNCH_FILE).write_text(text)
            with self.subTest(text), self.assertLogs("glowstage.service", "WARNING"):
                self.assertIsNone(take_relaunch(self.root, now=lambda: 1000))
            self.assertFalse((self.root / service.RELAUNCH_FILE).exists())

    def test_a_note_with_other_options_or_a_odd_session_is_refused(self):
        for kw in ({"args": ["--evil"]}, {"args": ["--minimized", "--service"]}, {"args": "--minimized"}, {"args": [1]},
                   {"session": -1}, {"session": True}, {"session": "4"}, {"session": 1.5}, {"at": "now"}):
            self.note(**kw)
            with self.subTest(kw), self.assertLogs("glowstage.service", "WARNING"):
                self.assertIsNone(take_relaunch(self.root, now=lambda: 1000))

    def test_what_the_installer_writes_is_what_the_service_reads(self):
        updater.write_relaunch(6, ["--updated"], self.root, now=lambda: 50.0)
        self.assertEqual([p.name for p in self.root.iterdir()], [service.RELAUNCH_FILE])        # (no .tmp left)
        self.assertEqual(take_relaunch(self.root, now=lambda: 60.0), {"session": 6, "args": ["--updated"]})

    def test_the_service_starts_glowstage_for_it(self):
        started = []
        win = SimpleNamespace(session_signed_in=lambda s: s == 4, start_in_session=lambda *a: started.append(a) or 1)
        svc = service.Service(self.root, "x", Path(r"C:\Program Files\Glowstage"), win=win)
        updater.write_relaunch(4, ["--minimized", "--updated"], self.root)
        svc._relaunch()
        self.assertEqual(started, [(4, str(Path(r"C:\Program Files\Glowstage") / "Glowstage.exe"), ["--minimized", "--updated"],
                                    r"C:\Program Files\Glowstage")])

    def test_not_in_a_session_nobody_is_in(self):
        started = []
        win = SimpleNamespace(session_signed_in=lambda s: False, start_in_session=lambda *a: started.append(a))
        svc = service.Service(self.root, "x", self.root, win=win)
        updater.write_relaunch(4, ["--updated"], self.root)
        with self.assertLogs("glowstage.service", "INFO"):
            svc._relaunch()
        self.assertEqual(started, [])
        self.assertFalse((self.root / service.RELAUNCH_FILE).exists())

    def test_start_glowstage_starts_the_exe_next_to_the_service_and_nothing_else(self):
        got = []
        service.start_glowstage(2, ["--minimized", "--restarted"], Path(r"C:\Program Files\Glowstage"), lambda *a: got.append(a) or 9)
        self.assertEqual(got, [(2, r"C:\Program Files\Glowstage\Glowstage.exe", ["--minimized", "--restarted"], r"C:\Program Files\Glowstage")])


# ---- the watchdog ----------------------------------------------------------------------------------------

class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.started, self.active, self.shutting, self.clock = [], True, False, [1000.0]
        self.exit = {}
        self.wd = Watchdog(lambda s, a: self.started.append((s, a)) or 77, wait=lambda pid, cancel: self.exit.get(pid),
                           session_active=lambda s: self.active, shutting_down=lambda: self.shutting,
                           now=lambda: self.clock[0], delay=0, clock=lambda: 1_800_000_000.9)

    def end(self, code, pid=10, session=1):
        """The watched process ends with `code`: what the watch thread does, run here."""
        cancel = threading.Event()
        self.exit[pid] = code
        self.wd._watched[pid] = (session, cancel)
        self.wd._run(pid, session, cancel)
        return cancel

    def test_what_counts_as_a_crash(self):
        for code in (0xC0000005, 0xC0000409, 0xC00000FD, 0xCFFFFFFF, CRASH_EXIT_CODE):
            self.assertTrue(is_crash(code), hex(code))
        # (0xFFFFFFFF is what Stop-Process and .NET's Kill leave, 0xC000013A a console closed with Ctrl+C:
        # somebody ended it, like Task Manager's End task (1))
        for code in (0, 1, 2, 3, 0xBFFFFFFF, 0xC000013A, 0xD0000000, 0xFFFFFFFF, 69, 71, None, 255):
            self.assertFalse(is_crash(code), code)

    def test_a_crash_starts_it_again_minimized_in_that_session(self):
        for code in (0xC0000005, CRASH_EXIT_CODE):
            self.started.clear()
            self.end(code, session=5)
            self.assertEqual(self.started, [(5, ["--minimized", "--restarted=crash@1800000000"])], hex(code))

    def test_quitting_on_purpose_is_left_alone(self):
        for code in (0, 1, 2, None):
            self.end(code)
        self.assertEqual(self.started, [])

    def test_bye_means_no_restart(self):
        cancel = threading.Event()
        self.exit[10] = 0xC0000005
        self.wd._watched[10] = (1, cancel)
        self.wd.unwatch(10)                     # (said while the process was still there; it then crashes anyway)
        self.wd._run(10, 1, cancel)
        self.assertEqual(self.started, [])
        self.assertFalse(self.wd.is_watching(10))

    def test_a_session_that_is_not_active_is_not_started_in(self):
        self.active = False
        self.end(0xC0000005)
        self.assertEqual(self.started, [])

    def test_not_while_windows_shuts_down(self):
        self.shutting = True
        self.end(0xC0000005)
        self.wd.shutting_down = lambda: False
        self.wd.shutdown = True                 # (set when the service gets the pre-shutdown control)
        self.end(0xC0000005)
        self.assertEqual(self.started, [])

    def test_the_delay_comes_before_the_start_and_a_stop_during_it_cancels(self):
        self.wd.delay = 5
        waited = []

        class Cancel(threading.Event):
            def wait(self_inner, timeout=None):
                waited.append(timeout)
                return True                    # (the service is stopping)
        cancel = Cancel()
        self.exit[10] = 0xC0000005
        self.wd._watched[10] = (1, cancel)
        self.wd._run(10, 1, cancel)
        self.assertEqual(waited, [5])
        self.assertEqual(self.started, [])

    def test_at_most_three_restarts_per_ten_minutes_per_session(self):
        for _ in range(5):
            self.end(0xC0000005, session=1)
            self.clock[0] += 60
        self.assertEqual(len(self.started), 3)
        self.end(0xC0000005, session=2)             # (another person's session has its own count)
        self.assertEqual(len(self.started), 4)
        self.clock[0] += 600
        self.end(0xC0000005, session=1)             # (the first restart is more than ten minutes ago)
        self.assertEqual(len(self.started), 5)

    def test_it_says_when_it_gives_up(self):
        for _ in range(3):
            self.end(0xC0000005)
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            self.end(0xC0000005)
        self.assertIn("giving up", logs.output[0])

    def test_logging_off_forgets_the_session(self):
        for _ in range(3):
            self.end(0xC0000005, session=1)
        cancel = threading.Event()
        self.wd._watched[11] = (1, cancel)
        self.wd._watched[12] = (2, threading.Event())
        self.wd.forget_session(1)
        self.assertTrue(cancel.is_set())
        self.assertFalse(self.wd.is_watching(11))
        self.assertTrue(self.wd.is_watching(12))
        self.end(0xC0000005, session=1)              # (the next person to log in starts with a clean count)
        self.assertEqual(len(self.started), 4)

    def test_a_failing_start_doesnt_take_the_watchdog_down(self):
        def broken(session, args):
            raise OSError("no token")
        self.wd.start_app = broken
        with self.assertLogs("glowstage.service", "ERROR"):
            self.end(0xC0000005)

    def test_watch_runs_a_thread_that_restarts_after_a_crash(self):
        gate = threading.Event()
        done = threading.Event()
        wd = Watchdog(lambda s, a: self.started.append((s, a)) or done.set() or 1,
                      wait=lambda pid, cancel: (gate.wait(5), 0xC0000005)[1], session_active=lambda s: True, delay=0, clock=lambda: 1_800_000_000.9)
        self.assertTrue(wd.watch(10, 3))
        self.assertTrue(wd.watch(10, 3))                # (once more for the same pid: still one watch)
        self.assertTrue(wd.is_watching(10))
        self.assertEqual(len(wd._threads), 1)
        gate.set()
        self.assertTrue(done.wait(5))
        self.assertEqual(self.started, [(3, ["--minimized", "--restarted=crash@1800000000"])])

    def test_a_client_without_a_session_is_not_watched(self):
        self.assertFalse(self.wd.watch(10, None))

    def test_stop_ends_the_waits(self):
        wd = Watchdog(lambda s, a: self.started.append(1), wait=lambda pid, cancel: cancel.wait(10) and None,
                      session_active=lambda s: True, delay=0, clock=lambda: 1_800_000_000.9)
        wd.watch(10, 1)
        wd.watch(11, 1)
        t0 = time.monotonic()
        wd.stop()
        self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(self.started, [])


# ---- the service's folder ---------------------------------------------------------------------------------

class FakeAcl:
    """Who owns which folder, and the permissions that were set."""

    def __init__(self, owners=None):
        self.owners, self.set = dict(owners or {}), []

    def owner_sid(self, path):
        return self.owners.get(str(path), winsvc.SID_SYSTEM)

    def set_protected_dacl(self, path, sddl):
        self.set.append((path, sddl))
        self.owners.pop(path, None)         # (what the service has just set up is its own)


class DirTests(Tmp):
    def test_the_permissions_are_the_ones_asked_for(self):
        self.assertEqual(service.DIR_SDDL, "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;AU)")
        self.assertEqual(service.PIPE_SDDL, "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x0012019f;;;AU)")

    def test_a_new_folder_is_made_and_protected(self):
        acl = FakeAcl()
        path = self.root / "ProgramData" / "Glowstage" / "Service"
        prepare_dir(path, acl)
        self.assertTrue(path.is_dir())
        self.assertEqual(acl.set, [(str(path), service.DIR_SDDL)])

    def test_a_folder_that_is_there_gets_the_permissions_again(self):
        acl = FakeAcl()
        path = self.root / "Service"
        path.mkdir()
        (path / "keep.txt").write_text("x")
        prepare_dir(path, acl)
        self.assertEqual(acl.set, [(str(path), service.DIR_SDDL)])
        self.assertTrue((path / "keep.txt").exists())

    def test_a_folder_a_user_made_first_is_moved_aside(self):
        path = self.root / "Service"
        path.mkdir()
        (path / "planted.exe").write_text("x")
        acl = FakeAcl({str(path): "S-1-5-21-1-2-3-1001"})
        with self.assertLogs("glowstage.service", "ERROR"):
            prepare_dir(path, acl, now=lambda: 123)
        self.assertEqual((self.root / "Service.untrusted-123" / "planted.exe").read_text(), "x")
        self.assertEqual(list(path.iterdir()), [])
        self.assertEqual(acl.set, [(str(path), service.DIR_SDDL)])

    def test_a_parent_a_user_made_first_goes_aside_with_everything_in_it(self):
        parent = self.root / "Glowstage"
        path = parent / "Service"
        path.mkdir(parents=True)
        acl = FakeAcl({str(parent): "S-1-5-21-1-2-3-1001"})
        with self.assertLogs("glowstage.service", "ERROR"):
            prepare_dir(path, acl, now=lambda: 9)
        self.assertTrue((self.root / "Glowstage.untrusted-9" / "Service").is_dir())
        self.assertTrue(path.is_dir())

    def test_administrators_count_as_theirs(self):
        path = self.root / "Service"
        path.mkdir()
        acl = FakeAcl({str(path): winsvc.SID_ADMINISTRATORS})
        prepare_dir(path, acl)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_an_owner_that_cannot_be_read_is_not_trusted(self):
        path = self.root / "Service"
        path.mkdir()
        acl = FakeAcl({str(path): None})
        with self.assertLogs("glowstage.service", "ERROR"):
            prepare_dir(path, acl, now=lambda: 1)
        self.assertTrue((self.root / "Service.untrusted-1").is_dir())

    def test_a_folder_slipped_in_after_the_check_stops_the_service(self):
        path = self.root / "Service"
        acl = FakeAcl()
        real = acl.set_protected_dacl

        def slip(p, sddl):
            real(p, sddl)
            acl.owners[p] = "S-1-5-21-1-2-3-1001"
        acl.set_protected_dacl = slip
        with self.assertRaisesRegex(OSError, "belongs to somebody else"):
            prepare_dir(path, acl)


# ---- Windows' service manager's side ----------------------------------------------------------------------

class Status:
    def __init__(self):
        self.calls = []

    def set(self, state, accepted=0, exit_code=0, wait_hint_ms=0):
        self.calls.append((state, accepted, exit_code))


class FakeWin:
    """What Host and Service ask of winsvc, with the pipe not available (its name is "taken")."""

    def __init__(self):
        self.status = Status()
        self.handler = None

    def register_handler(self, name, handler):
        self.name, self.handler = name, handler
        return self.status

    def create_pipe_instance(self, *a):
        raise OSError(0, "taken", None, 5)

    PipeEnd = staticmethod(lambda handle: None)
    session_signed_in = staticmethod(lambda s: True)
    start_in_session = staticmethod(lambda *a: 1)
    wait_process = staticmethod(lambda pid, cancel: None)
    ERROR_FAILED_SERVICE_CONTROLLER_CONNECT = winsvc.ERROR_FAILED_SERVICE_CONTROLLER_CONNECT
    run_dispatcher = None


class HostTests(Tmp):
    def host(self, **parts):
        self.win = FakeWin()
        self.acl = FakeAcl()
        self.win.owner_sid, self.win.set_protected_dacl = self.acl.owner_sid, self.acl.set_protected_dacl
        svc = service.Service(self.root / "Service", r"\\.\pipe\Glowstage.Test.None", self.root, win=self.win,
                              own_exe=OWN_EXE, watchdog=parts.get("watchdog") or FakeWatchdogForHost(),
                              keeper=FakeKeeper(), installer=FakeInstaller())
        return service.Host(svc, self.win, logging_setup=lambda d: None)

    def run_host(self, host):
        t = threading.Thread(target=host.service_main, args=([],), daemon=True)
        t.start()
        return t

    def wait_for(self, host, state):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if any(c[0] == state for c in self.win.status.calls):
                return
            time.sleep(0.01)
        self.fail(f"never reached state {state}: {self.win.status.calls}")

    def test_start_run_stop(self):
        host = self.host()
        with self.assertLogs("glowstage.service", "ERROR") as logs:     # (the pipe name is taken: loud, but the service runs on)
            t = self.run_host(host)
            self.wait_for(host, winsvc.SERVICE_RUNNING)
        self.assertIn("COULD NOT BE CREATED", logs.output[0])
        self.assertEqual(host.on_control(winsvc.SERVICE_CONTROL_STOP, 0, None), winsvc.NO_ERROR)
        t.join(5)
        self.assertFalse(t.is_alive())
        accepted = winsvc.SERVICE_ACCEPT_STOP | winsvc.SERVICE_ACCEPT_PRESHUTDOWN | winsvc.SERVICE_ACCEPT_SESSIONCHANGE
        self.assertEqual(self.win.status.calls, [(winsvc.SERVICE_START_PENDING, 0, 0), (winsvc.SERVICE_RUNNING, accepted, 0),
                                                 (winsvc.SERVICE_STOP_PENDING, 0, 0), (winsvc.SERVICE_STOPPED, 0, 0)])
        self.assertEqual(host.exit_code, 0)

    def test_the_service_folder_is_prepared_before_anything_else(self):
        host = self.host()
        with self.assertLogs("glowstage.service", "ERROR"):
            t = self.run_host(host)
            self.wait_for(host, winsvc.SERVICE_RUNNING)
        self.assertEqual(self.acl.set, [(str(self.root / "Service"), service.DIR_SDDL)])
        host.on_control(winsvc.SERVICE_CONTROL_STOP, 0, None)
        t.join(5)

    def test_preshutdown_stops_cleanly_and_tells_the_watchdog(self):
        wd = FakeWatchdogForHost()
        host = self.host(watchdog=wd)
        with self.assertLogs("glowstage.service", "ERROR"):
            t = self.run_host(host)
            self.wait_for(host, winsvc.SERVICE_RUNNING)
        host.on_control(winsvc.SERVICE_CONTROL_PRESHUTDOWN, 0, None)
        t.join(5)
        self.assertTrue(wd.shutdown)
        self.assertTrue(wd.stopped)
        self.assertEqual(self.win.status.calls[-1][0], winsvc.SERVICE_STOPPED)

    def test_a_logoff_forgets_that_session_and_other_events_do_nothing(self):
        wd = FakeWatchdogForHost()
        host = self.host(watchdog=wd)
        with self.assertLogs("glowstage.service", "ERROR"):
            t = self.run_host(host)
            self.wait_for(host, winsvc.SERVICE_RUNNING)
        for event in (winsvc.WTS_SESSION_LOGOFF,):
            self.assertEqual(host.on_control(winsvc.SERVICE_CONTROL_SESSIONCHANGE, event, 3), winsvc.NO_ERROR)
        host.on_control(winsvc.SERVICE_CONTROL_SESSIONCHANGE, 5, 4)         # (a connect: not a logoff)
        self.assertEqual(wd.forgotten, [3])
        self.assertEqual(host.on_control(winsvc.SERVICE_CONTROL_INTERROGATE, 0, None), winsvc.NO_ERROR)
        self.assertEqual(host.on_control(0x99, 0, None), winsvc.ERROR_CALL_NOT_IMPLEMENTED)
        host.on_control(winsvc.SERVICE_CONTROL_STOP, 0, None)
        t.join(5)

    def test_a_service_that_cannot_start_reports_stopped_with_an_error(self):
        host = self.host()
        self.acl.set_protected_dacl = lambda p, s: (_ for _ in ()).throw(OSError("no rights"))
        host.service.win.set_protected_dacl = self.acl.set_protected_dacl
        with self.assertLogs("glowstage.service", "ERROR"):
            self.run_host(host).join(5)
        self.assertEqual(self.win.status.calls[-1], (winsvc.SERVICE_STOPPED, 0, 1))
        self.assertEqual(host.exit_code, 1)

    def test_started_by_hand_it_says_so_and_exits_with_2(self):
        root = service.logging.getLogger()
        saved = root.handlers[:], root.level
        self.addCleanup(lambda: (root.handlers.__setitem__(slice(None), saved[0]), setattr(root, "level", saved[1])))
        win = SimpleNamespace(run_dispatcher=lambda name, cb: winsvc.ERROR_FAILED_SERVICE_CONTROLLER_CONNECT,
                              ERROR_FAILED_SERVICE_CONTROLLER_CONNECT=winsvc.ERROR_FAILED_SERVICE_CONTROLLER_CONNECT)
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            self.assertEqual(service.main(win), 2)
        self.assertIn("started by Windows", logs.output[0])

    def test_the_dispatcher_gets_the_service_name(self):
        seen = []
        win = SimpleNamespace(run_dispatcher=lambda name, cb: seen.append(name) or 0,
                              ERROR_FAILED_SERVICE_CONTROLLER_CONNECT=winsvc.ERROR_FAILED_SERVICE_CONTROLLER_CONNECT)
        self.assertEqual(service.main(win), 0)
        self.assertEqual(seen, ["GlowstageService"])
        win.run_dispatcher = lambda name, cb: 5
        with self.assertLogs("glowstage.service", "ERROR"):
            self.assertEqual(service.main(win), 1)

    def test_openrgb_is_left_running_when_the_service_stops(self):
        keeper = FakeKeeper()
        svc = service.Service(self.root, "x", self.root, win=FakeWin(), keeper=keeper, installer=FakeInstaller(), watchdog=FakeWatchdogForHost())
        with self.assertLogs("glowstage.service", "ERROR"):
            svc.start()
        svc.stop()
        self.assertEqual(keeper.stopped, 0)


class FakeWatchdogForHost(FakeWatchdog):
    def __init__(self):
        super().__init__()
        self.shutdown, self.stopped, self.forgotten = False, False, []

    def forget_session(self, session):
        self.forgotten.append(session)

    def stop(self):
        self.stopped = True


if __name__ == "__main__":
    unittest.main()
