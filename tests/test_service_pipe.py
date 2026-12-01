"""Glowstage Service's pipe for real: the server and clients in this one process, on a pipe of their own
(\\\\.\\pipe\\Glowstage.Test.<random>), made with the real security descriptor. Proves the wire format
(one JSON line each way), the time a silent client gets, the 64 KiB cap, the limit on clients at once,
and that the first instance of a name can't be taken over.
"""

import json
import os
import time
import unittest
import uuid

from glowstage import service, winsvc
from glowstage.service import PipeServer, Requests
from tests.test_service import OWN_EXE, FakeInstaller, FakeKeeper, FakeWatchdog


def pipe_name() -> str:
    return rf"\\.\pipe\Glowstage.Test.{uuid.uuid4().hex}"


def connect(name: str):
    """Open the pipe the way a client must: when every instance is busy for a moment (the next one is made just
    after one was taken), Windows says so, and the client tries again."""
    end = time.monotonic() + 3
    while True:
        try:
            return open(name, "r+b", buffering=0)
        except FileNotFoundError:
            raise
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.02)


def read_line(f) -> dict:
    data = b""
    while not data.endswith(b"\n"):
        chunk = f.read(4096)
        if not chunk:
            break
        data += chunk
    return json.loads(data)


def ask(name: str, line: bytes) -> dict:
    with connect(name) as f:
        f.write(line)
        return read_line(f)


class Pipe(unittest.TestCase):
    def serve(self, answer=None, **kw) -> str:
        self.name = pipe_name()
        self.seen = []

        def default(line, client):
            self.seen.append((line, client))
            return b'{"ok":true,"echo":' + json.dumps(line.decode("utf-8", "replace")).encode() + b"}\n"
        server = PipeServer(self.name, answer or default, **kw)
        self.assertTrue(server.start())
        self.addCleanup(server.stop)
        return self.name

    def test_one_json_line_each_way_with_the_clients_pid_from_windows(self):
        name = self.serve()
        got = ask(name, b'{"cmd": "status"}\n')
        self.assertEqual(got, {"ok": True, "echo": '{"cmd": "status"}'})
        line, client = self.seen[0]
        self.assertEqual(client.pid, os.getpid())
        self.assertEqual(client.session, winsvc.process_session(os.getpid()))

    def test_a_long_wait_without_a_client_doesnt_end_the_pipe(self):
        # (it did: after an hour without a client the pipe was gone until the service restarted, and the app said
        # "Glowstage Service can't be reached". Here a wait lasts 0.2 s, so a few of them run out first.)
        name = self.serve(connect_wait=0.2)
        time.sleep(1.0)
        self.assertEqual(ask(name, b'{"cmd": "status"}\n')["ok"], True)
        time.sleep(0.5)
        self.assertEqual(ask(name, b'{"cmd": "status"}\n')["ok"], True)     # (and again after the next quiet spell)

    def test_many_requests_one_after_the_other_and_at_the_same_time(self):
        name = self.serve()
        for i in range(10):
            self.assertEqual(ask(name, b'{"n": %d}\n' % i)["echo"], '{"n": %d}' % i)
        first, second = connect(name), connect(name)
        try:
            second.write(b'{"who": 2}\n')
            first.write(b'{"who": 1}\n')
            self.assertEqual(read_line(first)["echo"], '{"who": 1}')
            self.assertEqual(read_line(second)["echo"], '{"who": 2}')
        finally:
            first.close()
            second.close()

    def test_a_request_without_a_newline_is_taken_when_the_client_closes(self):
        name = self.serve()
        with connect(name) as f:
            f.write(b'{"cmd": "x"}')
        end = time.monotonic() + 3
        while not self.seen and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(self.seen[0][0], b'{"cmd": "x"}')
        self.assertTrue(ask(name, b'{"again": 1}\n')["ok"])        # (the server is still there)

    def test_the_wire_with_the_real_requests(self):
        keeper = FakeKeeper()
        requests = Requests(keeper, FakeInstaller(), FakeWatchdog(), OWN_EXE, version="1.2.3", image_path=lambda pid: None)
        name = self.serve(requests.answer)
        self.assertEqual(ask(name, b'{"cmd": "status"}\n')["version"], "1.2.3")
        self.assertEqual(ask(name, b'{"cmd": "openrgb_start", "port": 6742}\n'), {"ok": True, "port": 6742})
        self.assertFalse(ask(name, b"garbage\n")["ok"])
        self.assertEqual(keeper.started, [6742])

    def test_a_client_that_sends_nothing_gets_an_answer_after_the_timeout_and_blocks_nobody(self):
        name = self.serve(read_timeout=0.5)
        silent = connect(name)
        try:
            t0 = time.monotonic()
            self.assertTrue(ask(name, b'{"x": 1}\n')["ok"])         # (another client is served at once)
            self.assertLess(time.monotonic() - t0, 0.4)
            got = read_line(silent)
            self.assertFalse(got["ok"])
            self.assertIn("in time", got["error"])
            self.assertGreaterEqual(time.monotonic() - t0, 0.45)
        finally:
            silent.close()

    def test_a_client_that_drips_bytes_still_runs_out_of_time(self):
        name = self.serve(read_timeout=0.6)
        with connect(name) as f:
            t0 = time.monotonic()
            while time.monotonic() - t0 < 0.5:
                f.write(b" ")
                time.sleep(0.1)
            time.sleep(0.3)
            got = read_line(f)
        self.assertIn("in time", got["error"])

    def test_more_than_64_kib_without_an_end_of_line_is_refused(self):
        name = self.serve()
        with connect(name) as f:
            f.write(b"x" * 70_000)
            got = read_line(f)
        self.assertEqual(got, {"ok": False, "error": "That request is too big."})
        self.assertEqual(self.seen, [])

    def test_a_line_over_the_limit_is_refused_even_with_its_end_of_line(self):
        name = self.serve()
        got = ask(name, b'{"a": "' + b"x" * 66_000 + b'"}\n')
        self.assertFalse(got["ok"])
        self.assertEqual(self.seen, [])

    def test_a_line_just_under_the_limit_is_answered(self):
        name = self.serve()
        line = b'{"a": "' + b"x" * (service.MAX_REQUEST - 20) + b'"}'
        self.assertTrue(len(line) < service.MAX_REQUEST)
        self.assertTrue(ask(name, line + b"\n")["ok"])

    def test_only_a_few_clients_are_handled_at_once(self):
        name = self.serve(read_timeout=3.0, max_clients=2)
        a, b = connect(name), connect(name)
        try:
            time.sleep(0.2)
            got = ask(name, b'{"x": 1}\n')
            self.assertFalse(got["ok"])
            self.assertIn("busy", got["error"])
        finally:
            a.close()
            b.close()
        time.sleep(0.5)
        self.assertTrue(ask(name, b'{"x": 1}\n')["ok"])        # (the places are free again)

    def test_an_answer_that_raises_doesnt_end_the_server(self):
        calls = []

        def sometimes_broken(line, client):
            calls.append(line)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return b'{"ok":true}\n'
        name = self.serve(sometimes_broken)
        with self.assertLogs("glowstage.service", "ERROR"), connect(name) as f:
            f.write(b'{"x": 1}\n')
            try:
                got = f.read(10)
            except OSError:
                got = b""                                       # (a broken pipe: Windows says it that way)
            self.assertEqual(got, b"")                          # (no answer, but a closed connection)
        self.assertTrue(ask(name, b'{"x": 2}\n')["ok"])

    def test_a_name_that_is_taken_is_never_shared(self):
        name = self.serve()
        other = PipeServer(name, lambda line, client: b"{}\n")
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            self.assertFalse(other.start())
        self.assertIn("COULD NOT BE CREATED", logs.output[0])
        self.assertTrue(ask(name, b'{"x": 1}\n')["ok"])          # (the first server is the one that answers)

    def test_the_first_instance_flag_refuses_a_second_creator(self):
        name = pipe_name()
        handle = winsvc.create_pipe_instance(name, True, service.PIPE_SDDL, 4096)
        try:
            with self.assertRaises(OSError):
                winsvc.create_pipe_instance(name, True, service.PIPE_SDDL, 4096)
        finally:
            winsvc.close_handle(handle)

    def test_a_bad_security_descriptor_is_an_error_not_an_open_pipe(self):
        with self.assertRaises(OSError):
            winsvc.create_pipe_instance(pipe_name(), True, "not an sddl", 4096)

    def test_stop_ends_the_server_and_the_pipe_is_gone(self):
        name = pipe_name()
        server = PipeServer(name, lambda line, client: b'{"ok":true}\n')
        self.assertTrue(server.start())
        self.assertTrue(ask(name, b"{}\n")["ok"])
        t0 = time.monotonic()
        server.stop()
        self.assertLess(time.monotonic() - t0, 3)
        with self.assertRaises(OSError):
            connect(name)


if __name__ == "__main__":
    unittest.main()
