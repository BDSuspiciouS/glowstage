"""The servers Glowstage runs (the phone remote on the Wi-Fi, CS2/Dota's game state on this PC) don't
let a misbehaving client hang them or pile up threads: a negative or absurd Content-Length is turned
away, a connection that goes quiet is closed, and only so many requests are handled at once.
Everything here is on 127.0.0.1 with ports Windows picks."""

import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

from glowstage.config import Config
from glowstage.devices.net import QuickHTTPServer, body_size
from glowstage.manager import DeviceManager
from glowstage.remote import Remote


def raw(port: int, request: bytes, wait: float = 5.0) -> bytes:
    """Send bytes, read what comes back until the server closes or `wait` passes."""
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
        s.sendall(request)
        out = b""
        try:
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                out += chunk
        except (socket.timeout, ConnectionResetError):
            pass
        return out


class BodySize(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(body_size({"Content-Length": "120"}, 1000), 120)
        self.assertEqual(body_size({}, 1000), 0)
        self.assertIsNone(body_size({"Content-Length": "-1"}, 1000))
        self.assertIsNone(body_size({"Content-Length": "abc"}, 1000))
        self.assertIsNone(body_size({"Content-Length": "1001"}, 1000))
        self.assertIsNone(body_size({"Content-Length": "٣"}, 1000))       # (a digit, but not one we read)


class PhoneRemote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.port = urlparse(self.r.url()).port
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def test_a_negative_length_is_answered_at_once_not_waited_on(self):
        start = time.monotonic()
        answer = raw(self.port, b"POST /api/do HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\n\r\n", wait=5)
        self.assertIn(b" 413 ", answer.split(b"\r\n")[0] + b" ")
        self.assertLess(time.monotonic() - start, 3)

    def test_a_length_that_isnt_a_number(self):
        answer = raw(self.port, b"POST /api/do HTTP/1.1\r\nHost: x\r\nContent-Length: lots\r\n\r\n", wait=5)
        self.assertIn(b" 413 ", answer.split(b"\r\n")[0] + b" ")

    def test_the_key_is_still_needed_with_a_proper_length(self):
        body = b'{"do": "off"}'
        answer = raw(self.port, b"POST /api/do HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        self.assertIn(b" 403 ", answer.split(b"\r\n")[0] + b" ")

    def test_the_handler_closes_a_connection_that_goes_quiet(self):
        handler = self.r._server.RequestHandlerClass
        self.assertLessEqual(handler.timeout, 15)


class AtOnce(unittest.TestCase):
    def test_more_than_the_cap_are_closed_at_once(self):
        release = threading.Event()
        started = []

        class Slow(BaseHTTPRequestHandler):
            def do_GET(self):
                started.append(1)
                release.wait(5)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        class Small(QuickHTTPServer):
            MAX_AT_ONCE = 2

        server = Small(("127.0.0.1", 0), Slow)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        socks = []
        try:
            for _ in range(2):
                s = socket.create_connection(("127.0.0.1", port), timeout=5)
                s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
                socks.append(s)
            deadline = time.monotonic() + 3
            while len(started) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(started), 2)
            third = socket.create_connection(("127.0.0.1", port), timeout=5)
            third.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            try:
                got = third.recv(100)
            except (ConnectionResetError, ConnectionAbortedError):     # (Windows may say it either way)
                got = b""
            self.assertEqual(got, b"")                # (closed without an answer)
            self.assertEqual(len(started), 2)
            third.close()
            release.set()                              # (the two finish; a new one is served again)
            for s in socks:
                s.recv(100)
            fourth = raw(port, b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            self.assertIn(b" 200 ", fourth.split(b"\r\n")[0] + b" ")
        finally:
            release.set()
            for s in socks:
                s.close()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
