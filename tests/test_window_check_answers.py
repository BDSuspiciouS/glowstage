"""How tools/window_check.py talks to the window (a pretend one here: a list of what comes in): an answer that arrives in
pieces is read whole, and a window that doesn't answer in time is a named problem instead of the end of the check."""

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent


def load_tool():
    spec = importlib.util.spec_from_file_location("window_check_under_test", ROOT / "tools" / "window_check.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", list(sys.path)):
        spec.loader.exec_module(module)
    return module


wc = load_tool()
LATE = object()      # nothing came in before the time was up


def frame(message: dict) -> bytes:
    data = json.dumps(message).encode()
    head = bytes([0x81, len(data)]) if len(data) < 126 else bytes([0x81, 126]) + len(data).to_bytes(2, "big")
    return head + data


def answer(n: int, value) -> bytes:
    return frame({"id": n, "result": {"result": {"value": value}}})


class Socket:
    def __init__(self, *comes):
        self.comes, self.sent = list(comes), []

    def recv(self, n):
        got = self.comes.pop(0) if self.comes else LATE
        if got is LATE:
            raise TimeoutError("timed out")
        if len(got) > n:
            self.comes.insert(0, got[n:])
        return got[:n]

    def sendall(self, data):
        self.sent.append(data)

    def settimeout(self, seconds):
        pass


def tools(*comes):
    d = wc.DevTools.__new__(wc.DevTools)
    d.sock, d.next_id, d.events, d.slow, d.buf, d.at = Socket(*comes), 0, [], [], bytearray(), 0
    return d


class Answers(unittest.TestCase):
    def test_an_answer_in_pieces(self):
        whole = answer(1, "x" * 300)
        self.assertEqual(tools(whole[:1], whole[1:3], whole[3:90], whole[90:]).js("1"), "x" * 300)

    def test_a_message_cut_off_by_a_timeout_is_read_whole_the_next_time(self):
        event = frame({"method": "Log.entryAdded", "params": {"text": "y" * 200}})
        d = tools(event[:50], LATE, event[50:], answer(1, 7))
        with self.assertRaises(TimeoutError):
            d._recv()
        self.assertEqual(d.js("7"), 7)
        self.assertEqual([e["method"] for e in d.events], ["Log.entryAdded"])

    def test_two_messages_at_once(self):
        d = tools(answer(1, "a") + answer(2, "b"))
        self.assertEqual([d.js("a"), d.js("b")], ["a", "b"])

    def test_no_answer_says_what_was_asked_and_a_late_one_is_not_mixed_up(self):
        d = tools(LATE, answer(1, "late") + answer(2, "mine"))
        with self.assertRaises(wc.NoAnswer) as e:
            d.js("something()", "openKeys")
        self.assertIn("openKeys", str(e.exception))
        self.assertEqual(d.js("other()"), "mine")

    def test_a_slow_answer_is_listed(self):
        d = tools(answer(1, 1), answer(2, 1))
        with mock.patch.object(wc.time, "monotonic", side_effect=[0.0, wc.SLOW + 2.0, 10.0, 10.1]):
            d.js("a()", "openBackups")
            d.js("b()", "openHistory")
        self.assertEqual(len(d.slow), 1)
        self.assertIn("openBackups", d.slow[0])


class Dialogs(unittest.TestCase):
    def test_a_dialog_without_an_answer_is_named_and_the_others_are_still_read(self):
        asked = []

        class Window:
            def js(self, expression, what=""):
                asked.append(what)
                if what == "openCountdown":
                    raise wc.NoAnswer(f"no answer within 10 seconds: {what}")
                return ["(openKeys) undefined"] if what == "openKeys" else []

        found = wc.broken_text(Window())
        self.assertEqual(found, ["no answer within 10 seconds: openCountdown", "broken text (openKeys) undefined"])
        for call in wc.DIALOGS:
            self.assertIn(call.split("(")[0], asked)
        self.assertIn("setup: keyboard", asked)


if __name__ == "__main__":
    unittest.main()
