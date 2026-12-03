"""The app's side of Glowstage Service (servicelink.py), against a fake server on a pipe of the test's own.

The pipe is a real Windows named pipe with a name made for each test (\\\\.\\pipe\\Glowstage.Test.<random>), served by
a thread in this process, so the client's real code runs: connecting, the server check, writing and reading with
a time limit. What Windows says about the service is a fake (the Service Control Manager is never asked), and the
real pipe name of the service is never touched."""

import ctypes
import json
import os
import threading
import time
import unittest
import uuid
from ctypes import wintypes as wt
from unittest import mock

from glowstage import servicelink
from glowstage.servicelink import ServiceState

PIPE_ACCESS_DUPLEX = 3
ERROR_PIPE_CONNECTED = 535
INVALID = ctypes.c_void_p(-1).value


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateNamedPipeW.restype = wt.HANDLE
    k.CreateNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p]
    k.ConnectNamedPipe.argtypes = [wt.HANDLE, ctypes.c_void_p]
    for name in ("ReadFile", "WriteFile"):
        getattr(k, name).argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k.FlushFileBuffers.argtypes = [wt.HANDLE]
    k.DisconnectNamedPipe.argtypes = [wt.HANDLE]
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.CreateFileW.restype = wt.HANDLE
    k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    return k


class FakeService:
    """One connection on a pipe: reads the request line, hands it to `handler`, writes what that returns
    (bytes; None = say nothing until the test ends)."""

    def __init__(self, handler):
        self.name = rf"\\.\pipe\Glowstage.Test.{uuid.uuid4().hex}"
        self.handler = handler
        self.requests: list[bytes] = []
        self.stop = threading.Event()
        self.k = _k32()
        self.pipe = self.k.CreateNamedPipeW(self.name, PIPE_ACCESS_DUPLEX, 0, 1, 65536, 65536, 0, None)
        assert self.pipe not in (None, 0, INVALID), "the test pipe couldn't be made"
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        k = self.k
        k.ConnectNamedPipe(self.pipe, None)         # (a client that was there first: "already connected", also fine)
        data, buf, n = bytearray(), ctypes.create_string_buffer(4096), wt.DWORD()
        while b"\n" not in data:
            if not k.ReadFile(self.pipe, buf, 4096, ctypes.byref(n), None) or not n.value:
                break                               # (the client left without a request)
            data += buf.raw[:n.value]
        if b"\n" in data:
            self.requests.append(bytes(data))
            answer = self.handler(bytes(data))
            if answer is None:
                self.stop.wait(10)
            else:
                out = ctypes.create_string_buffer(answer, len(answer))
                k.WriteFile(self.pipe, out, len(answer), ctypes.byref(n), None)
                k.FlushFileBuffers(self.pipe)
        k.DisconnectNamedPipe(self.pipe)
        k.CloseHandle(self.pipe)

    def close(self):
        self.stop.set()
        if self.thread.is_alive():                  # (nobody connected: let the thread's wait end)
            h = self.k.CreateFileW(self.name, 0xC0000000, 0, None, 3, 0, None)
            if h not in (None, 0, INVALID):
                self.k.CloseHandle(h)
        self.thread.join(5)


def answer(**reply):
    return json.dumps(reply).encode() + b"\n"


class OnPipe(unittest.TestCase):
    """A running service whose pipe is this test's own."""

    def setUp(self):
        servicelink.forget()
        self.addCleanup(servicelink.forget)
        self.pid = os.getpid()                      # (the fake server runs in this process)
        self.state = ServiceState(True, True, self.pid)
        for p in (mock.patch.object(servicelink, "_query", lambda: self.state),):
            p.start()
            self.addCleanup(p.stop)
        self.servers: list[FakeService] = []
        self.addCleanup(lambda: [s.close() for s in self.servers])

    def serve(self, handler) -> FakeService:
        server = FakeService(handler)
        self.servers.append(server)
        p = mock.patch.object(servicelink, "SERVICE_PIPE", server.name)
        p.start()
        self.addCleanup(p.stop)
        return server

    @staticmethod
    def sent(server) -> dict:
        return json.loads(server.requests[0].decode("utf-8"))


class Requests(OnPipe):
    def test_status(self):
        server = self.serve(lambda req: answer(ok=True, version="0.9.14", watching=False,
                                               openrgb={"installed": True, "running": False, "port": None}))
        reply = servicelink.status()
        self.assertEqual(reply["version"], "0.9.14")
        self.assertEqual(server.requests, [b'{"cmd":"status"}\n'])       # (one compact line, UTF-8, ends with a newline)

    def test_openrgb_start_sends_the_port_and_gives_the_port_back(self):
        server = self.serve(lambda req: answer(ok=True, port=6750))
        self.assertEqual(servicelink.openrgb_start(6743), 6750)
        self.assertEqual(self.sent(server), {"cmd": "openrgb_start", "port": 6743})

    def test_openrgb_start_without_a_port_in_the_answer_keeps_the_asked_one(self):
        self.serve(lambda req: answer(ok=True))
        self.assertEqual(servicelink.openrgb_start(6742), 6742)

    def test_openrgb_stop(self):
        server = self.serve(lambda req: answer(ok=True))
        self.assertTrue(servicelink.openrgb_stop())
        self.assertEqual(self.sent(server), {"cmd": "openrgb_stop"})

    def test_install_update(self):
        server = self.serve(lambda req: answer(ok=True))
        self.assertTrue(servicelink.install_update(r"C:\Temp\g.zip", r"C:\Temp\g.zip.sig", "minimized"))
        self.assertEqual(self.sent(server), {"cmd": "install_update", "zip": r"C:\Temp\g.zip",
                                             "sig": r"C:\Temp\g.zip.sig", "then": "minimized"})

    def test_hello_and_bye(self):
        for name, call in (("hello", servicelink.hello), ("bye", servicelink.bye)):
            with self.subTest(name):
                server = self.serve(lambda req: answer(ok=True, watching=True))
                self.assertTrue(call())
                self.assertEqual(self.sent(server), {"cmd": name})

    def test_two_requests_in_a_row(self):
        for _ in range(2):
            self.serve(lambda req: answer(ok=True))
            self.assertTrue(servicelink.hello())

    def test_a_no_gives_the_services_words(self):
        self.serve(lambda req: answer(ok=False, error="The signature isn't valid."))
        self.assertFalse(servicelink.install_update(r"C:\a.zip", r"C:\a.zip.sig", "window"))
        self.assertEqual(servicelink.last_error(), "The signature isn't valid.")

    def test_a_good_answer_clears_the_last_error(self):
        self.serve(lambda req: answer(ok=False, error="Not now."))
        servicelink.hello()
        self.serve(lambda req: answer(ok=True))
        self.assertTrue(servicelink.hello())
        self.assertEqual(servicelink.last_error(), "")

    def test_a_no_without_words_still_says_something(self):
        self.serve(lambda req: answer(ok=False))
        self.assertIsNone(servicelink.status())
        self.assertTrue(servicelink.last_error())

    def test_an_answer_that_isnt_one(self):
        for junk in (b"not json\n", b"[1, 2]\n", b'{"fine": true}\n', b'{"ok": "yes"}\n'):
            with self.subTest(junk):
                self.serve(lambda req, junk=junk: junk)
                self.assertIsNone(servicelink.status())
                self.assertIn("isn't one", servicelink.last_error())

    def test_an_answer_that_ends_without_its_newline(self):
        self.serve(lambda req: b'{"ok":true}')
        self.assertTrue(servicelink.hello())

    def test_bad_input_never_reaches_the_pipe(self):
        server = self.serve(lambda req: answer(ok=True))
        for port in (0, 80, 1023, 65536, True, "6742", None, 6742.0):
            with self.subTest(port=port):
                self.assertIsNone(servicelink.openrgb_start(port))
        self.assertFalse(servicelink.install_update("a", "b", "later"))
        self.assertFalse(servicelink.install_update("a" * 70_000, "b", "window"))   # (over 64 KiB)
        self.assertEqual(server.requests, [])

    def test_the_longest_name_that_fits_goes_through(self):
        server = self.serve(lambda req: answer(ok=True))
        self.assertTrue(servicelink.install_update("C:\\" + "a" * 20_000 + ".zip", "C:\\b.sig", "closed"))
        self.assertEqual(len(server.requests), 1)


class Trouble(OnPipe):
    def test_a_server_that_says_nothing_is_given_up_on(self):
        self.serve(lambda req: None)
        began = time.monotonic()
        self.assertIsNone(servicelink._request({"cmd": "status"}, 0.5))
        self.assertLess(time.monotonic() - began, 4)
        self.assertIn("didn't answer", servicelink.last_error())

    def test_the_limits_are_the_ones_asked_for(self):
        self.assertEqual((servicelink.QUICK, servicelink.START_OPENRGB, servicelink.INSTALL_UPDATE), (3.0, 180.0, 300.0))
        for fn, limit in ((lambda: servicelink.status(), servicelink.QUICK), (lambda: servicelink.hello(), servicelink.QUICK),
                          (lambda: servicelink.bye(), servicelink.QUICK), (lambda: servicelink.openrgb_stop(), servicelink.QUICK),
                          (lambda: servicelink.openrgb_start(6742), servicelink.START_OPENRGB),
                          (lambda: servicelink.install_update("a", "b", "window"), servicelink.INSTALL_UPDATE)):
            with self.subTest(limit=limit), mock.patch.object(servicelink, "_exchange", return_value=b'{"ok":true}') as ex:
                fn()
                self.assertEqual(ex.call_args[0][2], limit)

    def test_a_server_that_is_not_the_service_is_not_trusted(self):
        """Another program that made the pipe first is never sent a word, nor believed."""
        self.state = ServiceState(True, True, self.pid + 1)
        server = self.serve(lambda req: answer(ok=True))
        self.assertIsNone(servicelink.openrgb_start(6742))
        self.assertEqual(server.requests, [])
        self.assertIn("isn't served by Glowstage Service", servicelink.last_error())
        other = self.serve(lambda req: answer(ok=True))         # (an update is the request that matters most)
        self.assertFalse(servicelink.install_update(r"C:\a.zip", r"C:\a.zip.sig", "window"))
        self.assertEqual(other.requests, [])
        self.assertIn("isn't served by Glowstage Service", servicelink.last_error())

    def test_a_pipe_that_is_not_there(self):
        p = mock.patch.object(servicelink, "SERVICE_PIPE", rf"\\.\pipe\Glowstage.Test.{uuid.uuid4().hex}")
        p.start()
        self.addCleanup(p.stop)
        self.assertFalse(servicelink.hello())
        self.assertIn("can't be reached", servicelink.last_error())

    def test_no_running_service_means_no_pipe_at_all(self):
        self.state = ServiceState(True, False, 0)
        with mock.patch.object(servicelink, "_exchange", side_effect=AssertionError("the pipe was touched")):
            self.assertIsNone(servicelink.status())
            self.assertFalse(servicelink.bye())
            self.assertIsNone(servicelink.openrgb_start(6742))
            self.assertFalse(servicelink.install_update("a", "b", "window"))

    def test_the_service_that_stopped_is_noticed_without_waiting_for_the_cache(self):
        self.assertTrue(servicelink.available())
        self.state = ServiceState(True, False, 0)
        self.assertTrue(servicelink.available())            # (still kept for a while)
        self.assertFalse(servicelink.hello())               # (a request looks for itself, and so remembers)
        self.assertFalse(servicelink.available())


class FakeAdvapi:
    """advapi32 as the Service Control Manager would answer: which calls were made, and what it says."""

    def __init__(self, exists=True, state=4, pid=1234, manager=True):
        self.exists, self.state, self.pid, self.manager_ok = exists, state, pid, manager
        self.calls: list[tuple] = []

    def OpenSCManagerW(self, machine, db, access):
        self.calls.append(("manager", access))
        return 11 if self.manager_ok else 0

    def OpenServiceW(self, manager, name, access):
        self.calls.append(("service", name, access))
        return 22 if self.exists else 0

    def QueryServiceStatusEx(self, service, level, info, size, needed):
        self.calls.append(("query", level))
        info._obj.dwCurrentState, info._obj.dwProcessId = self.state, self.pid
        return 1

    def CloseServiceHandle(self, handle):
        self.calls.append(("close", handle))
        return 1


class IsTheServiceThere(unittest.TestCase):
    def setUp(self):
        servicelink.forget()
        self.addCleanup(servicelink.forget)
        self.now = [1000.0]
        p = mock.patch.object(servicelink, "_clock", lambda: self.now[0])
        p.start()
        self.addCleanup(p.stop)

    def fake(self, **kw):
        adv = FakeAdvapi(**kw)
        p = mock.patch.object(servicelink, "_advapi", lambda: adv)
        p.start()
        self.addCleanup(p.stop)
        return adv

    def test_not_installed_is_quiet_and_never_touches_the_pipe(self):
        adv = self.fake(exists=False)
        with mock.patch.object(servicelink, "_exchange", side_effect=AssertionError("the pipe was touched")):
            self.assertFalse(servicelink.available())
            self.assertEqual(servicelink.describe(), {"installed": False, "running": False, "reachable": True})
            self.assertIsNone(servicelink.status())
        self.assertNotIn("query", [c[0] for c in adv.calls])
        self.assertEqual([c for c in adv.calls if c[0] == "service"][0][2], servicelink.SERVICE_QUERY_STATUS)
        self.assertEqual(adv.calls[0], ("manager", servicelink.SC_MANAGER_CONNECT))       # (no more rights than that)

    def test_every_handle_is_closed(self):
        adv = self.fake()
        servicelink.available()
        self.assertEqual([c[1] for c in adv.calls if c[0] == "close"], [22, 11])

    def test_no_manager_is_the_same_as_no_service(self):
        self.fake(manager=False)
        self.assertEqual(servicelink.describe(), {"installed": False, "running": False, "reachable": True})

    def test_running(self):
        self.fake(state=4, pid=777)
        self.assertEqual(servicelink._query(), ServiceState(True, True, 777))
        self.assertTrue(servicelink.available())
        self.assertEqual(servicelink.describe(), {"installed": True, "running": True, "reachable": True})

    def test_installed_but_stopped(self):
        for state in (1, 2, 3, 5, 7):            # (stopped, starting, stopping, continuing, paused)
            with self.subTest(state):
                self.fake(state=state, pid=0)
                self.assertEqual(servicelink._query(), ServiceState(True, False, 0))

    def test_the_answer_is_kept_for_half_a_minute(self):
        adv = self.fake()
        servicelink.available()
        servicelink.available()
        servicelink.describe()
        self.assertEqual(sum(1 for c in adv.calls if c[0] == "manager"), 1)
        self.now[0] += servicelink.CACHE_SECONDS - 1
        servicelink.available()
        self.assertEqual(sum(1 for c in adv.calls if c[0] == "manager"), 1)
        self.now[0] += 2
        servicelink.available()
        self.assertEqual(sum(1 for c in adv.calls if c[0] == "manager"), 2)

    def test_the_real_service_manager_is_asked_the_right_way(self):
        """Read-only questions to the real Service Control Manager about services that aren't ours: the calls
        and the status structure are right, and a service that doesn't exist is simply not installed."""
        with mock.patch.object(servicelink, "SERVICE_NAME", "GlowstageNoSuchServiceForTests"):
            self.assertEqual(servicelink._query(), ServiceState(False, False, 0))
        with mock.patch.object(servicelink, "SERVICE_NAME", "EventLog"):       # (Windows' own, always running)
            state = servicelink._query()
        self.assertTrue(state.installed and state.running)
        self.assertGreater(state.pid, 4)

    def test_windows_failing_to_answer_is_not_an_error(self):
        def boom():
            raise OSError("no advapi32")
        with mock.patch.object(servicelink, "_advapi", boom):
            self.assertFalse(servicelink.available())


if __name__ == "__main__":
    unittest.main()
