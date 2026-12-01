"""Small failures that used to end a thread for good or hang a caller: the service's pipe loop and its first
instance, the log of a start that failed, the wait for an update, the folder probe of the updater, the phone
remote's address lookup, process calls with a time limit, the hotkey worker and the command loop.
Every Windows service API, pipe peer, process and network call is a fake here."""

import logging
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import commandline, hotkeys, remote, service, servicelink, updater, winutil
from glowstage.commandline import Command, CommandBox
from glowstage.service import PipeServer
from tests.test_service import FakeWin as HostFakeWin


def wait_for(check, seconds=5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


# ---- the service's pipe -------------------------------------------------------------------------------

class FakeEnd:
    def __init__(self, win, n):
        self.win, self.n, self.closed = win, n, False

    def connect(self, stop, wait):
        try:
            self.win.clients.get(timeout=min(wait, 0.05))
            return True
        except queue.Empty:
            return False

    def close(self):
        self.closed = True

    def disconnect(self):
        pass


class FakePipeWin:
    """create_pipe_instance / PipeEnd as the pipe server uses them. `first_fails`: how many tries at the first
    instance say "taken"; `clients` holds one token per client that connects."""

    def __init__(self, first_fails=0):
        self.first_fails, self.made, self.clients = first_fails, 0, queue.Queue()
        self.ends = []

    def create_pipe_instance(self, name, first, sddl, buffer):
        if first and self.first_fails > 0:
            self.first_fails -= 1
            raise OSError(0, "taken", None, 5)
        self.made += 1
        return self.made

    def PipeEnd(self, handle):
        end = FakeEnd(self, handle)
        self.ends.append(end)
        return end


class CountingServer(PipeServer):
    """A pipe server whose client handling is only counted (the slot is given back as _handle does)."""

    def __init__(self, win, **kw):
        super().__init__(r"\\.\pipe\Glowstage.Fake", lambda line, client: b"{}\n", win=win,
                         connect_wait=0.05, error_wait=0.01, max_clients=2, **kw)
        self.handled = []

    def _handle(self, end):
        self.handled.append(end.n)
        self._slots.release()


class PipeLoop(unittest.TestCase):
    def serve(self, win=None, **kw):
        self.win = win or FakePipeWin()
        server = CountingServer(self.win, **kw)
        self.addCleanup(server.stop)
        return server

    def test_a_problem_that_is_no_oserror_doesnt_end_the_pipe(self):
        # (it did: a RuntimeError such as "can't start new thread" ended the pipe thread for good)
        server = self.serve()
        real, boom = server._dispatch, [RuntimeError("can't start new thread")]

        def flaky(end):
            if boom:
                raise boom.pop()
            real(end)
        server._dispatch = flaky
        with self.assertLogs("glowstage.service", "ERROR"):
            self.assertTrue(server.start())
            self.win.clients.put(1)
            self.assertTrue(wait_for(lambda: not boom))
            time.sleep(0.2)
        self.win.clients.put(2)
        self.assertTrue(wait_for(lambda: server.handled), "the pipe stopped serving after the problem")
        self.assertTrue(server._thread.is_alive())

    def test_a_thread_that_cant_start_gives_the_slot_back_and_the_pipe_goes_on(self):
        server = self.serve()
        failing = [True]

        class T(threading.Thread):
            def start(self):
                if self.name == "pipe-client" and failing:
                    failing.pop()
                    raise RuntimeError("can't start new thread")
                super().start()
        with mock.patch.object(service.threading, "Thread", T), self.assertLogs("glowstage.service", "ERROR"):
            self.assertTrue(server.start())
            self.win.clients.put(1)
            self.assertTrue(wait_for(lambda: not failing))
            self.assertTrue(wait_for(lambda: server._slots._value == 2), "the slot of the failed client leaked")
            self.win.clients.put(2)
            self.assertTrue(wait_for(lambda: server.handled))
        self.assertTrue(any(e.closed for e in self.win.ends[:2]), "the client that got no thread was left open")

    def test_a_first_instance_that_cant_be_made_is_tried_again(self):
        # (it wasn't: the service ran on without a pipe until it was restarted)
        server = self.serve(FakePipeWin(first_fails=3), retry_every=0.05)
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            self.assertFalse(server.start())
            self.win.clients.put(1)
            self.assertTrue(wait_for(lambda: server.handled), "the pipe never came up")
        self.assertEqual(len([o for o in logs.output if "COULD NOT BE CREATED" in o]), 1)      # (logged once)
        self.assertEqual(self.win.first_fails, 0)

    def test_the_retry_stops_with_the_service(self):
        server = self.serve(FakePipeWin(first_fails=10 ** 6), retry_every=0.05)
        with self.assertLogs("glowstage.service", "ERROR"):
            server.start()
        server.stop()
        self.assertFalse(server._thread.is_alive())


class ServiceLogs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_main_logs_an_uncaught_thread_exception(self):
        old = threading.excepthook
        self.addCleanup(setattr, threading, "excepthook", old)
        win = HostFakeWin()
        win.run_dispatcher = lambda name, fn: 0
        service.main(win)

        def boom():
            raise ValueError("nobody caught this")
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            t = threading.Thread(target=boom, name="somewhere")
            t.start()
            t.join()
        self.assertIn("somewhere", logs.output[0])
        self.assertIn("nobody caught this", "\n".join(logs.output))

    def test_a_start_that_fails_before_the_log_exists_is_written_down(self):
        win = HostFakeWin()
        svc = service.Service(self.root / "Service", r"\\.\pipe\Glowstage.Test.None", self.root, win=win)
        svc.prepare = mock.Mock(side_effect=OSError("the folder belongs to somebody else"))
        host = service.Host(svc, win, logging_setup=lambda d: self.fail("logging must not be set up"))
        with self.assertLogs("glowstage.service", "ERROR"):
            host.service_main([])
        text = (self.root / "service-start.log").read_text(encoding="utf-8")
        self.assertIn("the folder belongs to somebody else", text)
        self.assertEqual(host.exit_code, 1)

    def test_a_start_that_fails_after_the_log_exists_leaves_no_extra_file(self):
        win = HostFakeWin()
        svc = service.Service(self.root / "Service", r"\\.\pipe\Glowstage.Test.None", self.root, win=win)
        svc.prepare = lambda: None
        svc.start = mock.Mock(side_effect=RuntimeError("late"))
        host = service.Host(svc, win, logging_setup=lambda d: None)
        with self.assertLogs("glowstage.service", "ERROR"):
            host.service_main([])
        self.assertFalse((self.root / "service-start.log").exists())


# ---- updates ------------------------------------------------------------------------------------------

class UpdateParts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        updater._writable_seen.clear()
        self.addCleanup(updater._writable_seen.clear)

    def test_the_service_gets_five_minutes_to_install_an_update(self):
        self.assertGreaterEqual(servicelink.INSTALL_UPDATE, 300.0)

    def test_the_folder_is_probed_once_a_minute_not_every_call(self):
        folder = Path(self.tmp.name)
        with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=Path.write_bytes) as write:
            for _ in range(5):
                self.assertTrue(updater._writable(folder))
        self.assertEqual(write.call_count, 1)
        key = updater.os.path.normcase(str(folder))
        updater._writable_seen[key] = (time.monotonic() - updater.WRITABLE_CACHE - 1, False)      # (the answer is old now)
        self.assertTrue(updater._writable(folder))

    def test_every_probe_has_a_name_of_its_own(self):
        names = []
        real = Path.write_bytes

        def record(self, data):
            names.append(self.name)
            return real(self, data)
        with mock.patch.object(Path, "write_bytes", record):
            for sub in ("a", "b", "c"):
                folder = Path(self.tmp.name) / sub
                folder.mkdir()
                updater._writable(folder)
        self.assertEqual(len(set(names)), 3, names)
        self.assertEqual(list(Path(self.tmp.name).glob("*/.glowstage-write-test*")), [])        # (and they are cleaned up)

    def test_a_folder_that_cant_be_written_says_no(self):
        with mock.patch.object(Path, "write_bytes", side_effect=PermissionError("no")):
            self.assertFalse(updater._writable(Path(self.tmp.name)))


# ---- the phone remote ---------------------------------------------------------------------------------

class RemoteAddress(unittest.TestCase):
    def remote(self):
        config = SimpleNamespace(data={"remote": {"on": True, "port": 0, "token": "tok"}}, save_soon=lambda: None)
        return remote.Remote(None, config)

    def test_with_the_remote_off_the_network_is_not_asked(self):
        r = self.remote()
        with mock.patch.object(remote, "lan_ip", side_effect=AssertionError("asked")):
            self.assertEqual(r.url(), "")
            self.assertEqual(r.describe()["url"], "")

    def test_the_address_is_asked_every_thirty_seconds_at_most(self):
        r = self.remote()
        r._server = SimpleNamespace(server_address=("0.0.0.0", 8123))
        with mock.patch.object(remote, "lan_ip", return_value="192.168.1.5") as ask:
            for _ in range(5):
                self.assertEqual(r.url(), "http://192.168.1.5:8123/?k=tok")
            self.assertEqual(ask.call_count, 1)
            r._ip = (r._ip[0] - remote.LAN_IP_CACHE - 1, r._ip[1])
            r.url()
            self.assertEqual(ask.call_count, 2)

    def test_no_route_is_kept_too(self):
        r = self.remote()
        r._server = SimpleNamespace(server_address=("0.0.0.0", 8123))
        with mock.patch.object(remote, "lan_ip", return_value="") as ask:
            for _ in range(3):
                self.assertEqual(r.url(), "")
            self.assertEqual(ask.call_count, 1)


# ---- processes with a time limit ----------------------------------------------------------------------

def hang(*args, **kw):
    raise subprocess.TimeoutExpired(args[0] if args else "x", kw.get("timeout", 0))


class ProcessLimits(unittest.TestCase):
    def test_every_schtasks_call_has_a_limit_and_a_hang_is_a_failure(self):
        seen = []

        def fake(*args, **kw):
            seen.append(kw.get("timeout"))
            return subprocess.CompletedProcess(args[0], 0, stdout="<xml/>", stderr="")
        with mock.patch.object(winutil.subprocess, "run", fake), mock.patch.object(winutil, "openrgb_task", lambda: "T"):
            self.assertEqual(winutil._task_xml("T"), "<xml/>")
            self.assertTrue(winutil.run_openrgb_task())
            self.assertTrue(winutil.end_openrgb_task())
        self.assertEqual(len(seen), 3)
        self.assertTrue(all(isinstance(t, (int, float)) and 0 < t <= 30 for t in seen), seen)
        with mock.patch.object(winutil.subprocess, "run", hang), mock.patch.object(winutil, "openrgb_task", lambda: "T"), \
                self.assertLogs("glowstage.winutil", "WARNING"):
            self.assertIsNone(winutil._task_xml("T"))
            self.assertFalse(winutil.run_openrgb_task())
            self.assertFalse(winutil.end_openrgb_task())

    def test_the_start_menu_entry_gives_up(self):
        seen = []

        def fake(*args, **kw):
            seen.append(kw.get("timeout"))
            return subprocess.CompletedProcess(args[0], 0, stdout="", stderr="")
        with mock.patch.object(winutil.subprocess, "run", fake):
            self.assertTrue(winutil.make_shortcut())
        self.assertTrue(seen and 0 < seen[0] <= 30, seen)
        with mock.patch.object(winutil.subprocess, "run", hang), self.assertLogs("glowstage.winutil", "WARNING"):
            self.assertFalse(winutil.make_shortcut())

    def test_a_command_shortcut_that_hangs_raises_oserror(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = []

            def slow(*args, **kw):
                seen.append(kw.get("timeout"))
                return hang(*args, **kw)
            with self.assertLogs("glowstage.winutil", "WARNING"), self.assertRaises(OSError):
                winutil.make_command_shortcut("Movie night", ["--preset", "Movie night"], folder=Path(tmp),
                                              icon=Path(tmp) / "x.ico", run=slow)
            self.assertTrue(seen and 0 < seen[0] <= 30, seen)


# ---- hotkeys ------------------------------------------------------------------------------------------

class HotkeyWorker(unittest.TestCase):
    def test_a_stuck_action_doesnt_hold_up_the_message_loop_and_order_is_kept(self):
        hk = hotkeys.Hotkeys(SimpleNamespace())
        release, done = threading.Event(), []

        def pressed(action):
            if action == "stuck":
                release.wait(5)
            if action == "boom":
                raise RuntimeError("an action failed")
            done.append(action)
        hk._pressed = pressed
        self.addCleanup(hk._stop_worker)
        self.addCleanup(release.set)
        t0 = time.monotonic()
        with self.assertLogs("glowstage.hotkeys", "ERROR"):
            for action in ("stuck", "boom", "one", "two"):
                hk._hand_over(action)            # (what the message loop does for each key)
            self.assertLess(time.monotonic() - t0, 1.0, "the loop waited for an action")
            self.assertEqual(done, [])
            release.set()
            self.assertTrue(wait_for(lambda: done == ["stuck", "one", "two"]), done)

    def test_the_worker_ends_when_hotkeys_are_switched_off(self):
        hk = hotkeys.Hotkeys(SimpleNamespace())
        hk._pressed = lambda action: None
        hk._hand_over("x")
        worker = hk._worker
        hk._stop_worker()
        worker.join(2)
        self.assertFalse(worker.is_alive())


# ---- the command loop ---------------------------------------------------------------------------------

class CommandLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "commands"
        self.box = CommandBox(self.folder, f"Glowstage.Test.R{time.time_ns()}")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.box.stop)

    def test_a_deeply_nested_file_is_dropped(self):
        self.folder.mkdir(parents=True)
        bad = self.folder / "00000000000000000001.json"
        bad.write_text("[" * 200_000, encoding="utf-8")
        with self.assertLogs("glowstage.commandline", "WARNING"):
            self.assertEqual(self.box.take(), [])
        self.assertFalse(bad.exists())

    def test_an_error_in_the_loop_doesnt_end_the_thread(self):
        real, failures, got = self.box.take, [MemoryError(), RecursionError()], []

        def take():
            if failures:
                raise failures.pop(0)
            return real()
        self.box.take = take
        with self.assertLogs("glowstage.commandline", "ERROR"):
            self.box.serve(got.append)
            self.assertTrue(wait_for(lambda: not failures))
            self.box.send(Command(color="#ff0000"))
            self.assertTrue(wait_for(lambda: got), "the commands thread ended")
        self.assertEqual(got[0].color, "#ff0000")


if __name__ == "__main__":
    unittest.main()
