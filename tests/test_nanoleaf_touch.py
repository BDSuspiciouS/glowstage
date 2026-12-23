"""Touch actions on Nanoleaf panels (nanotouch.py), against a fake Nanoleaf on 127.0.0.1 that writes server-sent events.
No real panel, no LAN request, no app part started: the manager is built but not started, its lights are stand-ins, and the
workers that would send to them are replaced by recorders."""

import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from queue import Empty, Queue
from types import SimpleNamespace
from unittest import mock

from glowstage import nanotouch
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.nanoleaf import NanoleafDevice
from glowstage.manager import DeviceManager
from glowstage.nanotouch import CHOICES, DEFAULT_ACTIONS, GESTURES, NanoTouch, clean_settings, parse_line
from glowstage.state import LightState
from tests.test_battery import FakeLight

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
NANO = "nanoleaf:1"


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def event(gesture, panel=-1) -> bytes:
    return b'data: {"events":[{"panelId":%d,"gesture":%d}]}\n\n' % (panel, gesture)


def touch_threads():
    return [t for t in threading.enumerate() if t.name.startswith("nanoleaf-touch") and t.is_alive()]


class FakeNanoleaf:
    """The panels' event stream: answers a GET with 200 and then writes whatever send() is given, until drop() or close()."""

    def __init__(self, status=200):
        self.status = status
        self.requests: list[str] = []
        self.times: list[float] = []
        self.hang_up_first = 0          # close the first N connections right after the request, with no answer
        self.client_closed = 0          # connections the app closed from its side
        self._open: list[Queue] = []
        self._lock = threading.Lock()
        self._stop = False
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        conn.settimeout(2.0)
        data = b""
        try:
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(2048)
                if not chunk:
                    return
                data += chunk
        except OSError:
            return
        with self._lock:
            number = len(self.requests)
            self.requests.append(data.split(b"\r\n", 1)[0].decode())
            self.times.append(time.monotonic())
        if number < self.hang_up_first:
            conn.close()
            return
        queue: Queue = Queue()
        try:
            conn.sendall(f"HTTP/1.0 {self.status} X\r\nContent-Type: text/event-stream\r\n\r\n".encode())
            with self._lock:
                self._open.append(queue)
            conn.settimeout(0.02)
            while not self._stop:
                try:
                    out = queue.get_nowait()
                except Empty:
                    out = b""
                if out is None:
                    return
                if out:
                    conn.sendall(out)
                try:
                    if conn.recv(1) == b"":
                        with self._lock:
                            self.client_closed += 1
                        return
                except socket.timeout:
                    time.sleep(0.005)
        except OSError:
            with self._lock:
                self.client_closed += 1
        finally:
            with self._lock:
                if queue in self._open:
                    self._open.remove(queue)
            conn.close()

    def connected(self) -> int:
        with self._lock:
            return len(self._open)

    def send(self, data: bytes) -> None:
        with self._lock:
            for q in self._open:
                q.put(data)

    def drop(self) -> None:
        with self._lock:
            for q in self._open:
                q.put(None)

    def close(self):
        self._stop = True
        self.sock.close()


class Rig(unittest.TestCase):
    """A manager with the Nanoleaf (pointing at the fake) and one lamp, both on at 60%; the workers are recorders."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = m = DeviceManager(self.config)
        self.server = FakeNanoleaf()
        self.nano = NanoleafDevice(NANO, "Shapes", "127.0.0.1", self.server.port, "tok")
        self.nano.online = True
        self.lamp = FakeLight("lamp", "room")
        self.lamp.name = "Lamp"
        self.sent = []
        for d in (self.nano, self.lamp):
            m._register(d)
            old = m.workers[d.id]
            getattr(old, "stop", lambda: None)()
            m.workers[d.id] = SimpleNamespace(submit=lambda st, *a, _id=d.id, **k: self.sent.append((_id, st)),
                                              busy=False, stop=lambda: None)
            m._applied.add(d.id)
            m.states[d.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#336699", "brightness": 60})
        self.nt = m.nanotouch
        self.nt.double_wait, self.nt.backoff, self.nt.read_timeout = 0.15, (0.05, 0.3), 0.05

    def tearDown(self):
        self.m.nanotouch.stop()
        self.server.close()
        self.nano._sock.close()
        self.m.micmute.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def enable(self, **actions):
        """Touch actions on, with these (the others keep their defaults), and wait until the stream is connected."""
        self.m.nanotouch.set_settings(NANO, {"on": True, "actions": actions})
        self.assertTrue(wait_for(lambda: self.server.connected() >= 1), "the stream never connected")

    def on(self, dev_id):
        return self.m.states[dev_id].on


class Parsing(unittest.TestCase):
    def test_the_six_gestures(self):
        self.assertEqual({0: "tap", 1: "double", 2: "up", 3: "down", 4: "left", 5: "right"}, GESTURES)
        for number, name in GESTURES.items():
            self.assertEqual([name], parse_line(event(number).strip()))

    def test_several_events_in_one_line(self):
        self.assertEqual(["tap", "up"], parse_line(b'data: {"events":[{"panelId":3,"gesture":0},{"panelId":-1,"gesture":2}]}'))

    def test_other_lines_are_nothing(self):
        for line in (b"", b"id: 4", b": keep-alive", b"event: 4", b"data:", b"data: nope", b"data: [1]", b"data: 5", b"data: null",
                     b'data: {"events": "x"}', b'data: {"events": [5, null, []]}', b'data: {"events": [{"gesture": 99}]}',
                     b'data: {"events": [{"gesture": true}]}', b'data: {"events": [{"gesture": "1"}]}',
                     b'data: {"events": [{"gesture": 1.5}]}', b"data: \xff\xfe", b"data: " + b"[" * 100000):
            self.assertEqual([], parse_line(line), line[:40])

    def test_a_huge_line_is_ignored(self):
        line = b'data: {"events":[{"gesture":1}],"pad":"' + b"x" * 100000 + b'"}'
        self.assertEqual([], parse_line(line))


class Settings(Rig):
    def test_defaults_double_tap_switches_all_lights(self):
        self.assertEqual({"on": False, "actions": DEFAULT_ACTIONS}, {k: self.nt.settings(NANO)[k] for k in ("on", "actions")})
        self.assertEqual("lights", DEFAULT_ACTIONS["double"])
        self.assertEqual(["none"] * 5, [v for k, v in DEFAULT_ACTIONS.items() if k != "double"])

    def test_off_by_default_no_stream(self):
        time.sleep(0.2)
        self.assertEqual(0, len(self.server.requests))
        self.assertEqual([], touch_threads())

    def test_saved_and_shown_to_the_window(self):
        self.nt.set_settings(NANO, {"on": False, "actions": {"up": "brighter", "right": f"preset:{self.m.preset_names()[0]}"}})
        shown = self.m.snapshot()
        nano = next(d for d in shown["devices"] if d["id"] == NANO)
        self.assertEqual("brighter", nano["touch"]["actions"]["up"])
        self.assertEqual("lights", nano["touch"]["actions"]["double"])
        self.assertNotIn("touch", next(d for d in shown["devices"] if d["id"] == "lamp"))
        self.assertEqual([c[0] for c in CHOICES], [c[0] for c in shown["touchChoices"]])
        self.assertEqual(self.config.data["nanoleaf_touch"][NANO]["actions"]["up"], "brighter")

    def test_only_offered_actions_and_real_presets(self):
        names = self.m.preset_names()
        good = clean_settings({"on": True, "actions": {"tap": "show", "right": f"preset:{names[0]}"}}, names)
        self.assertEqual("show", good["actions"]["tap"])
        for bad in ({"on": True, "actions": {"tap": "format_disk"}}, {"on": True, "actions": {"tap": "preset:No such preset"}},
                    {"on": True, "actions": {"shake": "lights"}}, {"on": "yes", "actions": {}}, {"on": True, "actions": []},
                    {"on": True, "actions": {"tap": 5}}, {"on": True, "actions": {"tap": None}}, "lights", None, [], 5):
            with self.assertRaises(ValueError, msg=bad):
                clean_settings(bad, names)

    def test_the_api_refuses_what_is_not_offered(self):
        app = SimpleNamespace(manager=self.m, config=self.config, window=None)
        api = Api(app)
        self.assertTrue(api.set_nanoleaf_touch(NANO, False, {"tap": "next_preset"}).get("ok"))
        self.assertEqual("next_preset", self.nt.settings(NANO)["actions"]["tap"])
        for args in ((NANO, False, {"tap": "nope"}), (NANO, False, {"tap": "preset:Gone"}), (NANO, "yes", {}), (NANO, True, "x"),
                     ("lamp", True, {}), ("no-such-light", True, {}), (None, True, {})):
            self.assertFalse(api.set_nanoleaf_touch(*args).get("ok"), args)
        self.assertFalse(api.set_nanoleaf_touch(NANO).get("ok"))
        self.assertEqual("next_preset", self.nt.settings(NANO)["actions"]["tap"])     # (nothing refused changed it)

    def test_a_deleted_or_renamed_preset_follows(self):
        names = self.m.preset_names()
        self.nt.set_settings(NANO, {"on": False, "actions": {"up": f"preset:{names[0]}", "down": f"preset:{names[1]}"}})
        self.m.delete_preset(names[0])
        self.assertEqual("none", self.nt.settings(NANO)["actions"]["up"])
        self.m.rename_preset(names[1], "Renamed one")
        self.assertEqual("preset:Renamed one", self.nt.settings(NANO)["actions"]["down"])

    def test_a_hand_edited_file_still_reads(self):
        self.config.data["nanoleaf_touch"] = {NANO: {"on": True, "actions": {"tap": "bogus", "up": "brighter", "x": "y"}}, "other": 5}
        got = self.nt.settings(NANO)
        self.assertEqual(("brighter", "none"), (got["actions"]["up"], got["actions"]["tap"]))
        self.config.data["nanoleaf_touch"] = "oops"
        self.assertFalse(self.nt.settings(NANO)["on"])


class Gestures(Rig):
    def touch(self, gesture):
        self.server.send(event(gesture))

    def test_a_swipe_up_and_down_change_the_brightness(self):
        self.enable(up="brighter", down="darker")
        self.touch(2)
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness == 70))
        self.touch(3)
        self.touch(3)
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness == 50))

    def test_a_swipe_left_goes_to_the_next_preset_in_the_order_of_the_page(self):
        names = self.m.preset_names()
        self.config["settings"]["active_preset"] = names[1]
        self.enable(left="next_preset")
        self.touch(4)
        self.assertTrue(wait_for(lambda: self.config["settings"]["active_preset"] == names[2]))

    def test_a_swipe_right_switches_to_the_preset_you_picked(self):
        names = self.m.preset_names()
        self.enable(right=f"preset:{names[3]}")
        self.touch(5)
        self.assertTrue(wait_for(lambda: self.config["settings"]["active_preset"] == names[3]))

    def test_a_tap_runs_the_light_show_toggle(self):
        self.enable(tap="show", double="none")
        with mock.patch.object(self.m, "toggle_show") as toggle, mock.patch.object(self.m, "show_running", return_value=False):
            self.touch(0)
            self.assertTrue(wait_for(lambda: toggle.called))

    def test_the_default_double_tap_switches_everything_off_and_on(self):
        self.enable()
        self.touch(1)
        self.assertTrue(wait_for(lambda: not self.on("lamp") and not self.on(NANO)))
        self.touch(1)
        self.assertTrue(wait_for(lambda: self.on("lamp") and self.on(NANO)))

    def test_busy_and_countdown(self):
        self.enable(up="busy", down="countdown")
        with mock.patch.object(self.m.busy, "toggle") as busy, mock.patch.object(self.m.countdown, "start") as start:
            self.touch(2)
            self.touch(3)
            self.assertTrue(wait_for(lambda: busy.called and start.called))
            start.assert_called_once_with(10)

    def test_busy_without_a_light_chosen_does_nothing_and_does_not_end_the_stream(self):
        self.enable(up="busy", down="brighter")
        with mock.patch.object(self.m.busy, "toggle", side_effect=ValueError("no light")):
            self.touch(2)
            self.touch(3)
            self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness == 70))
        self.assertEqual(1, len(self.server.requests))

    def test_nothing_does_nothing(self):
        self.enable(double="none")
        for g in range(6):
            self.touch(g)
        time.sleep(0.4)
        self.assertEqual([], self.sent)

    def test_the_request_is_the_touch_events_of_this_light(self):
        self.enable()
        self.assertEqual("GET /api/v1/tok/events?id=4 HTTP/1.0", self.server.requests[0])


class SingleAndDoubleTap(Rig):
    def test_a_double_tap_does_not_also_run_the_single_tap_action(self):
        self.nt.double_wait = 0.4
        self.enable(tap="show", double="lights")
        with mock.patch.object(self.m, "toggle_show") as toggle, mock.patch.object(self.m, "show_running", return_value=False):
            self.server.send(event(0) + event(1))      # (some panels send the tap first)
            self.assertTrue(wait_for(lambda: not self.on("lamp")))
            time.sleep(0.7)
            toggle.assert_not_called()
            self.assertFalse(self.on("lamp"))

    def test_a_double_tap_alone_runs_once(self):
        self.enable(tap="show", double="lights")
        self.server.send(event(1))
        self.assertTrue(wait_for(lambda: not self.on("lamp")))
        time.sleep(0.4)
        self.assertFalse(self.on("lamp"))      # (not switched back on)

    def test_a_single_tap_waits_when_there_is_a_double_tap_action_then_runs(self):
        self.nt.double_wait = 0.4
        self.enable(tap="show", double="lights")
        with mock.patch.object(self.m, "toggle_show") as toggle, mock.patch.object(self.m, "show_running", return_value=False):
            began = time.monotonic()
            self.server.send(event(0))
            self.assertTrue(wait_for(lambda: toggle.called))
            self.assertGreaterEqual(time.monotonic() - began, 0.35)
            self.assertTrue(self.on("lamp"))        # (the double tap's action did not run)

    def test_a_single_tap_runs_at_once_without_a_double_tap_action(self):
        self.nt.double_wait = 2.0
        self.enable(tap="show", double="none")
        with mock.patch.object(self.m, "toggle_show") as toggle, mock.patch.object(self.m, "show_running", return_value=False):
            self.server.send(event(0))
            self.assertTrue(wait_for(lambda: toggle.called, timeout=1.0))

    def test_a_double_tap_action_without_a_single_tap_action_needs_no_wait(self):
        self.nt.double_wait = 2.0
        self.enable(tap="none", double="lights")
        self.server.send(event(1))
        self.assertTrue(wait_for(lambda: not self.on("lamp"), timeout=1.0))


class Reconnecting(Rig):
    def test_it_connects_again_after_the_stream_drops(self):
        self.enable(up="brighter")
        self.server.drop()
        self.assertTrue(wait_for(lambda: len(self.server.requests) >= 2 and self.server.connected() >= 1))
        self.server.send(event(2))
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness == 70))

    def test_a_panel_that_hangs_up_is_not_hammered(self):
        self.server.hang_up_first = 10 ** 6
        self.nt.backoff = (0.1, 0.4)
        self.nt.set_settings(NANO, {"on": True, "actions": {}})
        time.sleep(1.5)
        tries = len(self.server.requests)
        self.assertGreaterEqual(tries, 3)
        self.assertLessEqual(tries, 9, "waits must grow, not spin")        # 0.1, 0.2, 0.4, 0.4, ... in 1.5 seconds
        gaps = [b - a for a, b in zip(self.server.times, self.server.times[1:])]
        self.assertTrue(all(g >= 0.08 for g in gaps), gaps)
        self.assertGreater(gaps[-1], gaps[0])

    def test_a_refusal_is_waited_out_too(self):
        self.server.status = 401
        self.nt.backoff = (0.1, 0.4)
        self.nt.set_settings(NANO, {"on": True, "actions": {}})
        time.sleep(1.0)
        self.assertLessEqual(len(self.server.requests), 7)
        self.assertGreaterEqual(len(self.server.requests), 2)

    def test_nothing_listening_is_waited_out(self):
        self.server.close()
        self.nt.backoff = (0.1, 0.4)
        self.nt.set_settings(NANO, {"on": True, "actions": {}})
        time.sleep(0.8)
        self.assertEqual(1, len(touch_threads()))
        self.m.nanotouch.set_settings(NANO, {"on": False, "actions": {}})
        self.assertTrue(wait_for(lambda: not touch_threads()))


class Stopping(Rig):
    def test_it_stops_when_the_setting_goes_off(self):
        self.enable()
        self.assertEqual(1, len(touch_threads()))
        self.nt.set_settings(NANO, {"on": False, "actions": {}})
        self.assertTrue(wait_for(lambda: not touch_threads()))
        self.assertTrue(wait_for(lambda: self.server.client_closed >= 1))
        count = len(self.server.requests)
        time.sleep(0.4)
        self.assertEqual(count, len(self.server.requests))      # (and it does not come back)

    def test_it_stops_when_the_light_is_removed(self):
        self.enable()
        self.m.forget(NANO)
        self.assertTrue(wait_for(lambda: not touch_threads()))
        self.assertNotIn(NANO, self.config.data.get("nanoleaf_touch", {}))

    def test_it_stops_when_the_light_goes_offline_and_returns_with_it(self):
        self.enable()
        self.nano.online = False
        self.assertTrue(wait_for(lambda: not touch_threads()))
        self.nano.online = True
        self.m._changed()        # (what the connect does when the light answers again)
        self.assertTrue(wait_for(lambda: len(touch_threads()) == 1 and self.server.connected() >= 1))

    def test_it_stops_when_the_app_quits(self):
        self.enable()
        self.m.stop()
        self.assertTrue(wait_for(lambda: not touch_threads()))
        self.assertFalse(self.nt._streams)

    def test_a_pending_tap_does_not_run_after_quitting(self):
        self.nt.double_wait = 0.3
        self.enable(tap="brighter", double="lights")
        self.server.send(event(0))
        time.sleep(0.1)
        self.nt.stop()
        time.sleep(0.5)
        self.assertEqual(60, self.m.states["lamp"].brightness)

    def test_a_stream_that_was_ended_does_not_also_act_on_a_touch(self):
        self.nt.read_timeout = 1.5           # (the old stream is still waiting in its read when the new one connects)
        self.enable(up="brighter")
        self.nt.set_settings(NANO, {"on": False, "actions": {}})
        self.nt.set_settings(NANO, {"on": True, "actions": {"up": "brighter"}})
        self.assertTrue(wait_for(lambda: self.server.connected() >= 2), "the new stream never connected")
        self.server.send(event(2))
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness != 60))
        time.sleep(0.3)
        self.assertEqual(70, self.m.states["lamp"].brightness)       # (once, not once for each stream)

    def test_quitting_does_not_wait_for_each_stuck_stream_in_turn(self):
        release = threading.Event()
        self.addCleanup(release.set)
        stuck = [threading.Thread(target=release.wait, daemon=True) for _ in range(4)]
        for i, thread in enumerate(stuck):
            thread.start()
            self.nt._streams[f"nanoleaf:x{i}"] = (thread, threading.Event())
        self.nt.join_wait = 0.4
        began = time.monotonic()
        self.nt.stop()
        self.assertLess(time.monotonic() - began, 1.0)       # (4 streams of 0.4 s each would have taken 1.6 s)

    def test_one_stream_per_light_however_often_things_change(self):
        self.enable()
        for _ in range(10):
            self.m._changed()
        time.sleep(0.2)
        self.assertEqual(1, len(touch_threads()))
        self.assertEqual(1, len(self.server.requests))


class BadInput(Rig):
    def test_garbage_and_huge_lines_are_ignored_and_the_stream_goes_on(self):
        self.enable(up="brighter")
        huge_ok = b'data: {"events":[{"gesture":1}],"pad":"' + b"x" * 200000 + b'"}\n'
        no_end = b"data: " + b"y" * 50000          # (and then a line that ends late)
        self.server.send(b"hello\n\n: comment\nid: 4\ndata: {oops\ndata: [1,2]\ndata: \xff\n")
        self.server.send(b'data: {"events":[{"panelId":1,"gesture":99},{"gesture":true},{"gesture":"1"},7]}\n')
        self.server.send(huge_ok)
        self.server.send(no_end + b"z\n")
        self.server.send(event(2))
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness == 70))
        time.sleep(0.3)
        self.assertEqual(70, self.m.states["lamp"].brightness)     # (once; and no double tap from the huge line)
        self.assertTrue(self.on("lamp"))
        self.assertEqual(1, len(self.server.requests))

    def test_a_line_split_over_several_pieces_still_counts(self):
        self.enable(up="brighter")
        for piece in (b'da', b'ta: {"events":[{"pan', b'elId":-1,"gesture"', b':2}]}\n', b"\n"):
            self.server.send(piece)
            time.sleep(0.05)
        self.assertTrue(wait_for(lambda: self.m.states["lamp"].brightness == 70))

    def test_a_failing_action_does_not_end_the_stream(self):
        self.enable(up="brighter", down="darker")
        with mock.patch.object(self.m, "nudge_brightness", side_effect=[RuntimeError("boom"), None]) as nudge:
            self.server.send(event(2) + event(3))
            self.assertTrue(wait_for(lambda: nudge.call_count == 2))
        self.assertEqual(1, len(self.server.requests))


class UndoAndLocks(Rig):
    def test_a_touch_is_one_undo_step_and_says_why(self):
        self.enable()
        self.server.send(event(1))
        self.assertTrue(wait_for(lambda: not self.on("lamp")))
        steps = self.m.undo_history()["steps"]
        self.assertEqual(1, len(steps))
        self.assertIn("All off", steps[0]["what"])
        newest = self.m.change_log()[0]
        self.assertEqual("Touch on Shapes", newest["by"])
        self.assertTrue(self.m.undo())
        self.assertTrue(self.on("lamp") and self.on(NANO))

    def test_a_light_you_left_alone_is_left_alone(self):
        self.m.set_locked("lamp", True)
        self.enable(up="darker")
        self.server.send(event(1))
        self.assertTrue(wait_for(lambda: not self.on(NANO)))
        self.assertTrue(self.on("lamp"))
        self.server.send(event(2))
        self.server.send(event(3))
        self.assertTrue(wait_for(lambda: self.m.states[NANO].brightness == 60))
        self.assertEqual(60, self.m.states["lamp"].brightness)

    def test_a_preset_by_touch_is_named_in_undo(self):
        names = self.m.preset_names()
        self.enable(left=f"preset:{names[2]}")
        self.server.send(event(4))
        self.assertTrue(wait_for(lambda: self.config["settings"]["active_preset"] == names[2]))
        self.assertIn(f"Preset {names[2]}", self.m.undo_history()["steps"][0]["what"])
        self.assertEqual("Touch on Shapes", self.m.change_log()[0]["by"])


class Wiring(unittest.TestCase):
    """The window and the mock, by reading the source."""

    @classmethod
    def setUpClass(cls):
        cls.setup = (UI / "setup.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.api = (ROOT / "glowstage" / "api.py").read_text(encoding="utf-8")
        cls.manager = (ROOT / "glowstage" / "manager.py").read_text(encoding="utf-8")

    def test_the_block_is_on_the_light_row_with_names_for_screen_readers(self):
        self.assertIn("d.touch ? touchBlock(d) : null", self.setup)      # (in the light's open line)
        self.assertIn('h("span", { text: "Touch actions (beta)" })', self.setup)
        self.assertIn('"aria-label": `Touch actions on ${d.name}`', self.setup)
        self.assertIn('"aria-label": `${label} on ${d.name}`', self.setup)
        self.assertIn('role: "group"', self.setup[self.setup.index("function touchBlock"):])
        for label in ("Tap", "Double tap", "Swipe up", "Swipe down", "Swipe left", "Swipe right"):
            self.assertIn(f'"{label}"', self.setup)

    def test_the_window_calls_the_api_with_the_switch_and_the_choices(self):
        self.assertIn('callRaw("set_nanoleaf_touch", d.id, toggle.checked, actions)', self.setup)
        self.assertIn("x.touch", self.setup)                     # (a change redraws the page)
        self.assertIn("def set_nanoleaf_touch(self, dev_id, on, actions)", self.api)
        self.assertIn('d["touch"] = self.nanotouch.describe(dev_id)', self.manager)

    def test_the_mock_has_a_nanoleaf_with_touch_actions(self):
        self.assertIn("?nanotouch", self.mock)
        self.assertIn("/[?&]nanotouch\\b/", self.mock)
        self.assertIn("set_nanoleaf_touch:", self.mock)
        self.assertIn("touchChoices:", self.mock)
        shapes = self.mock[self.mock.index('id: "nanoleaf:1"'):]
        self.assertIn("touch: { on: NANOTOUCH", shapes[:900])

    def test_the_choices_the_window_gets_are_the_ones_the_mock_shows(self):
        for value, label in CHOICES:
            self.assertIn(f'["{value}", "{label}"]', self.mock)


class Quitting(unittest.TestCase):
    def test_the_manager_owns_one_and_stops_it(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            config = Config(Path(tmp) / "config.json")
            m = DeviceManager(config)
            self.assertIsInstance(m.nanotouch, NanoTouch)
            m.nanotouch.stop()
            m.nanotouch.sync()          # (after the stop nothing starts again)
            self.assertEqual([], touch_threads())
            m.micmute.stop()
            m._stop.set()
            with config.lock:
                config.closed = True


if __name__ == "__main__":
    unittest.main()
