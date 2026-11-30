"""The phone remote and its /do links against a hostile network and a hostile web page: what a browser is told
(no framing, no cache, no Referer, a Content-Security-Policy the page still works under), what the log may
hold (never the key), requests that are too big, too slow or not HTTP at all, and paths that aim at files.
Everything here is on 127.0.0.1 with a port Windows picks; raw sockets, so nothing tidies the request first."""

import base64
import contextlib
import hashlib
import io
import json
import logging
import re
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import remote
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.paths import UI_DIR
from glowstage.remote import Remote, page_policy
from tests.test_remote import FakeLight


def raw(port: int, data: bytes, wait: float = 5.0) -> tuple[bytes, bytes]:
    """Send these exact bytes and read the answer to its end: (head, body). Empty when the server just closes."""
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
        s.sendall(data)
        out = b""
        try:
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                out += chunk
        except OSError:
            pass
    head, _, body = out.partition(b"\r\n\r\n")
    return head, body


def status(head: bytes) -> int:
    """The status code of the answer, 0 when there is none (the connection was closed or reset, or it isn't HTTP)."""
    parts = head.split(b" ", 2)
    return int(parts[1]) if head.startswith(b"HTTP/") and len(parts) > 1 and parts[1].isdigit() else 0


class Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage() + (self.format(record) if record.exc_info else ""))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True, "brightness": 60})
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.port = int(self.r.url().split(":")[2].split("/")[0])
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def get(self, target: str, extra: bytes = b"") -> tuple[bytes, bytes]:
        return raw(self.port, b"GET " + target.encode() + b" HTTP/1.0\r\n" + extra + b"\r\n")

    def post(self, target: str, body: bytes, kind: bytes = b"application/json") -> tuple[bytes, bytes]:
        return raw(self.port, b"POST " + target.encode() + b" HTTP/1.0\r\nContent-Type: " + kind +
                   b"\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)

    def do(self, body) -> tuple[int, dict]:
        head, data = self.post(f"/api/do?k={self.key}", body if isinstance(body, bytes) else json.dumps(body).encode())
        return status(head), json.loads(data)


class Headers(Base):
    def test_every_answer_tells_the_browser_not_to_frame_cache_or_pass_it_on(self):
        for target in (f"/?k={self.key}", f"/api/state?k={self.key}", f"/manifest.webmanifest?k={self.key}",
                       f"/icon.png?k={self.key}", f"/nothing?k={self.key}", "/", f"/api/state?k=wrong"):
            with self.subTest(target=target):
                head, _ = self.get(target)
                text = head.decode().lower()
                self.assertIn("cache-control: no-store", text)
                self.assertIn("referrer-policy: no-referrer", text)
                self.assertIn("x-content-type-options: nosniff", text)
                self.assertIn("x-frame-options: deny", text)
                self.assertIn("frame-ancestors 'none'", text)
                self.assertEqual(text.count("content-security-policy"), 1)

    def test_no_answer_opens_itself_to_other_sites(self):
        head, _ = self.get(f"/api/state?k={self.key}", b"Origin: http://evil.example\r\n")
        self.assertNotIn(b"access-control", head.lower())
        head, _ = raw(self.port, f"OPTIONS /api/do?k={self.key} HTTP/1.0\r\nOrigin: http://evil.example\r\n"
                                 "Access-Control-Request-Method: POST\r\n\r\n".encode())
        self.assertNotIn(b"access-control", head.lower())
        self.assertNotEqual(status(head), 200)        # (a browser's preflight gets no yes, so a cross-site JSON POST never goes out)

    def test_the_page_policy_follows_the_page_and_allows_only_its_own_script(self):
        html = (UI_DIR / "phone.html").read_bytes()
        head, body = self.get(f"/?k={self.key}")
        self.assertEqual(body, html)
        script = re.search(rb"<script>(.*?)</script>", html.replace(b"\r\n", b"\n"), re.S).group(1)
        digest = "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode()
        csp = re.search(rb"(?i)content-security-policy: ([^\r\n]*)", head).group(1).decode()
        self.assertIn(f"script-src '{digest}'", csp)
        self.assertNotRegex(csp, r"script-src[^;]*unsafe")
        self.assertIn("connect-src 'self'", csp)
        self.assertEqual(csp, page_policy(html))

    def test_the_page_uses_nothing_the_policy_would_block(self):
        """If someone adds an inline handler, an inline style attribute or a second script, the page would break
        on a phone under the policy: this says so here."""
        html = (UI_DIR / "phone.html").read_text(encoding="utf-8")
        script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
        markup = html.replace(script, "")
        self.assertEqual(html.count("<script"), 1)
        self.assertNotRegex(markup, r"<[a-z][^>]*\son[a-z]+\s*=")          # onclick="..." and the like
        self.assertNotRegex(markup, r"<[a-z][^>]*\sstyle\s*=")             # style="..." attributes
        self.assertNotRegex(script, r"setAttribute\(\s*[\"']style|cssText|\.innerHTML\s*=(?!\s*\"\")|insertAdjacentHTML|\beval\(|new Function")
        self.assertNotRegex(markup, r"<(iframe|form|object|embed)\b")


class Key(Base):
    def test_the_key_is_compared_in_constant_time(self):
        with mock.patch.object(remote.hmac, "compare_digest", wraps=remote.hmac.compare_digest) as compare:
            self.get(f"/api/state?k={self.key}")
            self.get("/api/state?k=wrong")
        self.assertGreaterEqual(compare.call_count, 2)

    def test_odd_keys_are_a_plain_no(self):
        for key in ("%FF%FE", "%00", "a" * 5000, "%C3%A9", "", "k", self.key + "x", self.key[:-1]):
            with self.subTest(key=key[:20]):
                head, _ = self.get(f"/api/state?k={key}")
                self.assertEqual(status(head), 403)
        head, _ = self.get(f"/api/state?k=wrong&k={self.key}")            # (the first k counts)
        self.assertEqual(status(head), 403)

    def test_the_key_never_reaches_the_log_or_the_screen(self):
        records, err = Records(), io.StringIO()
        root = logging.getLogger()
        old = root.level
        root.addHandler(records)
        root.setLevel(logging.DEBUG)
        try:
            with contextlib.redirect_stderr(err):
                self.get(f"/api/state?k={self.key}")
                self.get(f"/do/nothing/at/all?k={self.key}")
                self.get(f"/do/brightness/zzz?k={self.key}")
                self.post(f"/api/do?k={self.key}", b"{not json")
                self.post(f"/api/do?k={self.key}", b'{"do": "explode"}')
                self.get(f"/{'a' * 70000}?k={self.key}")                         # (a request line too long)
                raw(self.port, f"GARBAGE {self.key}\r\n\r\n".encode())
                raw(self.port, f"GET /?k={self.key} HTTP/9.9\r\n\r\n".encode())
                raw(self.port, f"BREW /?k={self.key} HTTP/1.0\r\n\r\n".encode())
        finally:
            root.removeHandler(records)
            root.setLevel(old)
        self.assertNotIn(self.key, "\n".join(records.lines))
        self.assertNotIn(self.key, err.getvalue())

    def test_wrong_keys_write_nothing_to_the_log(self):
        records = Records()
        log = logging.getLogger("glowstage.remote")
        log.addHandler(records)
        try:
            for _ in range(20):
                self.get("/api/state?k=wrong")
                self.post("/api/do?k=wrong", b'{"do": "power", "on": false}')
        finally:
            log.removeHandler(records)
        self.assertEqual(records.lines, [])
        self.assertTrue(self.m.states["desk"].on)

    def test_a_site_that_doesnt_know_the_key_changes_nothing(self):
        """A cross-site link, image or form (GET, or a POST a form can make) has no key."""
        self.assertEqual(status(self.get("/do/off", b"Referer: http://evil.example/\r\n")[0]), 403)
        self.assertEqual(status(self.get("/do/off?k=")[0]), 403)
        for kind in (b"text/plain", b"application/x-www-form-urlencoded"):
            self.assertEqual(status(self.post("/api/do", b'{"do": "power", "on": false}', kind)[0]), 403)
            self.assertEqual(status(self.post("/do/off", b"", kind)[0]), 403)
        self.assertTrue(self.m.states["desk"].on)

    def test_a_stranger_with_a_big_body_gets_the_answer_without_it_being_read(self):
        started = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(b"POST /api/picture?k=wrong HTTP/1.0\r\nContent-Length: 500000\r\n\r\n")      # (the body never comes)
            got = s.recv(4096)
        self.assertIn(b" 403 ", got.split(b"\r\n", 1)[0])
        self.assertLess(time.monotonic() - started, 3)


class Limits(Base):
    def no_trace(self, head, body):
        self.assertNotIn(b"Traceback", head + body)
        self.assertNotIn(b'File "', head + body)

    def test_a_body_that_is_too_big_or_not_a_size(self):
        for length in (b"5000", b"99999999999", b"-1", b"abc", b"1e3", b"\xc2\xb2"):
            with self.subTest(length=length):
                head, body = raw(self.port, f"POST /api/do?k={self.key} HTTP/1.0\r\nContent-Length: ".encode() + length + b"\r\n\r\n")
                self.assertEqual(status(head), 413)
                self.no_trace(head, body)

    def test_a_head_that_is_too_big(self):
        for extra in (b"X-Pad: " + b"a" * 20000 + b"\r\n",
                      b"".join(b"X-%d: a\r\n" % i for i in range(150)),
                      b"".join(b"X-%d: %s\r\n" % (i, b"a" * 900) for i in range(40))):
            with self.subTest(size=len(extra)):
                head, body = self.get(f"/api/state?k={self.key}", extra)
                self.assertIn(status(head), (0, 431))       # (0: the PC closed on a client that was still sending: a reset)
                self.no_trace(head, body)
        self.assertEqual(status(self.get(f"/api/state?k={self.key}")[0]), 200)
        head, body = self.get("/a" * 12000)                                # (the request line alone)
        self.assertIn(status(head), (0, 414, 431))
        self.no_trace(head, body)

    def test_a_head_of_a_sensible_size_is_fine(self):
        agent = b"User-Agent: " + b"Mozilla/5.0 " * 100 + b"\r\nAccept: */*\r\nAccept-Language: en\r\n"
        self.assertEqual(status(self.get(f"/api/state?k={self.key}", agent)[0]), 200)

    def test_nonsense_is_a_400_without_a_trace(self):
        for data in (b"GARBAGE\r\n\r\n", b"\x00\x01\x02\r\n\r\n", b"GET\r\n\r\n", b"GET / HTTP/x.y\r\n\r\n",
                     b"GET / HTTP/1.0\r\nbroken header line\r\n\r\n", b"\xff\xfe\xfd\r\n\r\n", b"GET /\x00 HTTP/1.0\r\n\r\n"):
            with self.subTest(data=data):
                head, body = raw(self.port, data)
                self.assertIn(status(head), (0, 400, 403, 404, 505))
                self.no_trace(head, body)
        self.assertEqual(status(self.get(f"/api/state?k={self.key}")[0]), 200)      # (and the server still answers)

    def test_a_slow_client_is_cut_off(self):
        """One byte now and then keeps every single wait short, but the connection as a whole has its end."""
        with mock.patch.object(remote, "CONNECTION_DEADLINE", 0.6):
            started = time.monotonic()
            ended = None
            with socket.create_connection(("127.0.0.1", self.port), timeout=2) as s:
                s.settimeout(0.1)
                for byte in b"GET /api/state?k=" + b"a" * 100:
                    try:
                        s.sendall(bytes([byte]))
                        if s.recv(1) == b"":
                            ended = time.monotonic() - started
                            break
                    except socket.timeout:
                        pass
                    except OSError:
                        ended = time.monotonic() - started
                        break
                    if time.monotonic() - started > 4:
                        break
        self.assertIsNotNone(ended, "the connection was still open")
        self.assertLess(ended, 3)

    def test_a_quick_request_isnt_touched_by_the_deadline(self):
        head, _ = self.get(f"/api/state?k={self.key}")
        self.assertEqual(status(head), 200)


class Paths(Base):
    def test_only_the_phone_page_and_its_few_files_are_served(self):
        for target in ("/phone.html", "/index.html", "/app.js", "/stage.js", "/style.css", "/phone-mock.js", "/mock.js",
                       "/../glowstage/remote.py", "/%2e%2e/glowstage/remote.py", "/%2E%2E%2Fremote.py", "/..%5Cremote.py",
                       "/..\\remote.py", "/....//remote.py", "/C:/Windows/win.ini", "/C%3A%5CWindows%5Cwin.ini",
                       "/c:\\windows\\win.ini", "//etc/passwd", "/\\\\server\\share\\x", "/phone.html::$DATA", "/::$DATA",
                       "/index.html::$DATA", "/icon.png::$DATA", "/%00", "/%00.png", "/.git/config", "/ui/phone.html",
                       "/static/../phone.html", "/do", "/api", "/api/", "/api/state/"):
            with self.subTest(target=target):
                head, body = self.get(target.replace(" ", "%20") + f"?k={self.key}")
                self.assertIn(status(head), (400, 404))
                self.assertNotIn(b"<html", body.lower())
                self.assertNotIn(b"def ", body)

    def test_the_icon_takes_only_the_three_sizes(self):
        for size, ok in (("180", True), ("512", True), ("192", True), ("100000", False), ("-1", False), ("abc", False), ("1e9", False)):
            with self.subTest(size=size):
                head, body = self.get(f"/icon.png?k={self.key}&s={size}")
                self.assertEqual(status(head), 200)
                self.assertTrue(body.startswith(b"\x89PNG"))
                if not ok:
                    self.assertEqual(body, self.get(f"/icon.png?k={self.key}&s=192")[1])


class Inputs(Base):
    def test_a_number_made_of_dashes_or_odd_digits_is_a_no_in_our_words(self):
        for value in ("--5", "---", "-", "²", "٣٣", "5 5", "+5", "1_0", "0x10", "\n", "1" * 12):
            with self.subTest(value=value):
                self.assertIsNone(remote.whole(value))
                code, data = self.do({"do": "brightness", "value": value})
                self.assertEqual((code, data["error"]), (400, "Brightness goes from 1 to 100"))
        self.assertEqual(remote.whole(" -12 "), -12)
        self.assertEqual(self.m.states["desk"].brightness, 60)

    def test_errors_are_never_pythons_words(self):
        bodies = (b"{not json", b"\xff\xfe\x00", b"[" * 2000 + b"]" * 2000, b'{"do": "sleep", "minutes": "--5"}',
                  b'{"do": "countdown", "action": "start", "minutes": {}}', b'{"do": "countdown", "action": "start", "minutes": 5, "label": 7}',
                  b'{"do": "light_color", "id": "desk", "color": ["#ffffff"]}', b'{"do": ["power"]}', b'{"do": "group", "group": {}, "on": true}',
                  b'{"do": "breathe", "action": "start", "pattern": {"a": 1}}', b'{"do": "preset", "name": ["x"]}',
                  b'{"do": "brightness", "value": NaN}', b'{"do": "group_brightness", "group": "pc", "value": NaN}',
                  b'{"do": "light_brightness", "id": "desk", "value": Infinity}', b'{"do": "sleep", "minutes": -1}',
                  b'{"do": "sleep", "minutes": 99999999999999}', b'{"do": "note", "id": []}', b'{"do": "pause", "for": []}')
        for body in bodies:
            with self.subTest(body=body[:40]):
                code, data = self.do(body)
                self.assertEqual(code, 400)
                self.assertFalse(data["ok"])
                for word in ("codec", "Traceback", "NoneType", "unhashable", "invalid literal", "recursion", "object", "Expecting"):
                    self.assertNotIn(word, data["error"])
        self.assertEqual(self.m.states["desk"].brightness, 60)

    def test_a_refused_preset_leaves_undo_and_redo_alone(self):
        self.m.remember("One change")
        self.m.update(None, {"brightness": 20})
        self.assertTrue(self.m.undo())
        self.assertTrue(self.m.can_redo())
        for name in ("Nope", "x" * 3000, "", "line\nbreak"):
            with self.subTest(name=name[:10]):
                code, data = self.do({"do": "preset", "name": name})
                self.assertEqual((code, data["error"]), (400, "There's no such preset"))
        self.assertTrue(self.m.can_redo())

    def test_links_with_odd_values_are_a_400_or_404(self):
        cases = ("/do/brightness/nan", "/do/brightness/-5", "/do/brightness/99999999999999", "/do/brightness/%EF%BC%95",
                 "/do/brightness/5.5", "/do/brightness/%00", "/do/color/zzzzzz", "/do/color/%23ff8800", "/do/color/ff88",
                 "/do/color/" + "f" * 5000, "/do/flash/ff0000/99", "/do/flash/ff0000/-1", "/do/flash/ff0000/1/2/3",
                 "/do/flash/%00", "/do/sleep/-5", "/do/sleep/1e3", "/do/sleep/99999", "/do/pause/abc", "/do/pause/99999999999",
                 "/do/countdown/0", "/do/countdown/181", "/do/countdown/nan", "/do/countdown/5/" + "x" * 500,
                 "/do/countdown/5/%1b%5b31m", "/do/countdown/5/%00",
                 "/do/preset/" + "x" * 3000, "/do/preset/%00", "/do/effect/%00", "/do/group/%00/on", "/do/group/x/%00",
                 "/do/group/x", "/do/%00", "/do/../on", "/do//on", "/do/ON", "/do/on/extra", "/do/undo/1", "/do/show/maybe",
                 "/do/soundalerts/maybe", "/do/" + "a" * 3000)
        for target in cases:
            with self.subTest(target=target[:50]):
                head, body = self.get(f"{target}?k={self.key}")
                self.assertIn(status(head), (400, 404, 409), (target[:50], head))
                json.loads(body)
        self.assertEqual(self.m.states["desk"].brightness, 60)

    def test_a_label_cant_forge_a_log_line(self):
        records = Records()
        root = logging.getLogger()
        old = root.level
        root.addHandler(records)
        root.setLevel(logging.DEBUG)
        try:
            self.get(f"/do/countdown/5/ok%0A%5BFORGED%5D%0D%0AINFO%20fake?k={self.key}")       # (line breaks are one space)
            self.get(f"/do/countdown/5/%1b%5b31mred?k={self.key}")                                # (control characters: refused)
            self.get(f"/do/countdown/5/a%e2%80%a8b?k={self.key}")
            self.get(f"/do/preset/x%0AFORGED?k={self.key}")
            self.get(f"/do/effect/x%0AFORGED?k={self.key}")
            self.do({"do": "countdown", "action": "start", "minutes": 5, "label": "a\x1b[2Jb"})
        finally:
            root.removeHandler(records)
            root.setLevel(old)
        for line in records.lines:
            self.assertNotIn("\n", line)
            self.assertNotIn("\x1b", line)
            self.assertNotIn("\u2028", line)
        self.assertEqual([c["label"] for c in self.m.countdown.describe()["items"]], ["ok [FORGED] INFO fake", "a b"])


if __name__ == "__main__":
    unittest.main()
