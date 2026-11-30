"""The phone remote answers every strange request with a plain 400, never a dropped connection and
never Python's own words: a body that isn't an object, numbers that aren't numbers, infinity, a
very deep document. Everything here is on 127.0.0.1 with a port Windows picks."""

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.remote import Remote, whole
from tests.test_remote import FakeLight


class Whole(unittest.TestCase):
    def test_what_counts_as_a_whole_number(self):
        self.assertEqual(whole(40), 40)
        self.assertEqual(whole(40.0), 40)
        self.assertEqual(whole("40"), 40)
        for bad in (True, False, None, "abc", "4.5", 4.5, float("inf"), float("nan"), [], {}, "9" * 20):
            with self.subTest(value=bad):
                self.assertIsNone(whole(bad))


class Strange(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m._register(FakeLight("desk"))
        self.m.update(None, {"on": True, "brightness": 60})
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.base = self.r.url().split("/?")[0]
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def post(self, raw: bytes):
        req = urllib.request.Request(f"{self.base}/api/do?k={self.key}", data=raw, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_a_body_that_isnt_an_object(self):
        for raw in (b"[]", b"5", b"null", b'"x"'):
            with self.subTest(body=raw):
                code, data = self.post(raw)
                self.assertEqual(code, 400)
                self.assertFalse(data["ok"])

    def test_numbers_that_arent(self):
        for value in ("abc", None, True, "1e999"):
            with self.subTest(value=value):
                code, data = self.post(json.dumps({"do": "brightness", "value": value}).encode())
                self.assertEqual(code, 400)
                self.assertEqual(data["error"], "Brightness goes from 1 to 100")
        self.assertEqual(self.m.states["desk"].brightness, 60)

    def test_infinity(self):
        for body in (b'{"do": "brightness", "value": 1e999}', b'{"do": "sleep", "minutes": 1e999}'):
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)

    def test_a_very_deep_document(self):
        from glowstage.remote import MAX_BODY
        depth = min(MAX_BODY // 2, 1500)               # (deeper than Python will follow, still small enough to be read)
        code, data = self.post(b"[" * depth + b"]" * depth)
        self.assertEqual(code, 400)

    def test_a_proper_one_still_works(self):
        code, data = self.post(json.dumps({"do": "brightness", "value": 30}).encode())
        self.assertEqual(code, 200)
        self.assertEqual(self.m.states["desk"].brightness, 30)


if __name__ == "__main__":
    unittest.main()
