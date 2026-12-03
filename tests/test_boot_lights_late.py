"""Lights before sign-in wait for the controllers OpenRGB finds late (service_lights.apply_boot), and what the service
keeps of the last boot and shutdown (service_lights.LastStore, the status answer, the line in Setup → App).

Only fakes: a fake OpenRGB whose controllers appear in stages, fake clocks, no real socket, service or Windows.
"""

import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import service, service_lights, servicelink
from glowstage.service import Client, Requests
from tests.test_service import OWN_EXE, FakeInstaller, FakeKeeper, FakeWatchdog, FakeWin
from tests.test_service_lights import FakeClient, FakeController, KeeperAt, key, make_service, plain

ROOT = Path(__file__).resolve().parent.parent
RUNNER = Path(__file__).parent / "boot_lights_late_runner.js"
NOON = 1796299200       # (3 Dec 2026, 12:00 UTC: the same day in every time zone)


class Clock:
    """A clock that only moves when somebody waits on the stop event (and that never really waits)."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeStop(threading.Event):
    """The stop event of apply_boot: waiting moves the fake clock on; `at` (seconds -> callable) acts at those times."""

    def __init__(self, clock, at=None):
        super().__init__()
        self.clock, self.at, self.waits = clock, dict(at or {}), []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        self.clock.now += timeout or 0
        for when in sorted(self.at):
            if self.clock.now >= when:
                self.at.pop(when)()
        return self.is_set()


class Staged:
    """connect() of an OpenRGB whose controllers show up at set times (seconds on the fake clock); until `up` it refuses."""

    def __init__(self, clock, stages, up=0.0):
        self.clock, self.stages, self.up, self.calls = clock, stages, up, 0

    def __call__(self, port, timeout=1.0):
        self.calls += 1
        if self.clock.now < self.up:
            raise ConnectionRefusedError("OpenRGB isn't up yet")
        return FakeClient([c for at, c in self.stages if self.clock.now >= at])


class Late(unittest.TestCase):
    def setUp(self):
        self.ram1 = FakeController("Corsair Vengeance RGB DDR5", "I2C: bus 1 a", leds=2)
        self.ram2 = FakeController("Corsair Vengeance RGB DDR5", "I2C: bus 1 b", leds=2)
        self.mouse = FakeController("SteelSeries QCK Prism Cloth XL", "HID: \\\\?\\hid", leds=3)
        self.board = FakeController("X870E AORUS ELITE WIFI7", "I2C: bus 0", leds=4)
        self.everything = [self.ram1, self.ram2, self.mouse, self.board]
        self.entries = [{"key": key(c), "colors": [[1, 2, 3]]} for c in self.everything]
        self.clock = Clock()
        self.result = {}

    def boot(self, stages, stop=None, **kw):
        self.stop = stop or FakeStop(self.clock)
        self.rgb = Staged(self.clock, stages, kw.pop("up", 0.0))
        return service_lights.apply_boot(kw.pop("entries", self.entries), 6742, connect=self.rgb, color=plain, stop=self.stop,
                                         clock=self.clock, result=self.result, **{"every": 1.0, **kw})

    def test_the_ram_comes_first_and_the_rest_seconds_later_and_all_four_are_set(self):
        # (the real boot of 3 Dec: RAM at once, then nothing for a while, then the USB device and the motherboard)
        n = self.boot([(1, self.ram1), (1, self.ram2), (6, self.mouse), (6, self.board)])
        self.assertEqual(n, 4)
        for c in self.everything:
            self.assertEqual(len(c.sent), 1, c.name)
        self.assertEqual(self.result["planned"], 4)
        self.assertEqual((self.result["done"], self.result["missing"], self.result["ended"]), (4, [], "done"))
        self.assertLess(self.clock.now, 10)             # (and it stopped as soon as the last one was set)

    def test_a_count_that_stays_the_same_does_not_end_it_while_a_planned_one_is_missing(self):
        self.boot([(0, self.ram1), (0, self.ram2), (20, self.mouse), (30, self.board)])
        self.assertTrue(self.mouse.sent and self.board.sent)
        self.assertGreater(self.clock.now, 29)

    def test_each_controller_gets_its_colors_as_soon_as_it_shows_up_and_only_once(self):
        seen = []
        self.stop = FakeStop(self.clock, {3: lambda: seen.append((len(self.ram1.sent), len(self.mouse.sent)))})
        self.boot([(1, self.ram1), (1, self.ram2), (6, self.mouse), (6, self.board)], stop=self.stop)
        self.assertEqual(seen, [(1, 0)])                # (at 3 s the RAM was set already, the mouse not yet)
        self.assertEqual([len(c.sent) for c in self.everything], [1, 1, 1, 1])

    def test_a_key_that_never_appears_gives_up_at_the_deadline_and_says_which(self):
        n = self.boot([(1, self.ram1), (1, self.ram2), (4, self.board)], wait=60.0)
        self.assertEqual(n, 3)
        self.assertEqual(self.result["ended"], "deadline")
        self.assertEqual((self.result["planned"], self.result["done"]), (4, 3))
        self.assertEqual(self.result["missing"], ["SteelSeries QCK Prism Cloth XL"])
        self.assertGreaterEqual(self.clock.now, 60)
        self.assertLess(self.clock.now, 70)
        self.assertEqual(self.mouse.sent, [])

    def test_the_deadline_counts_from_the_first_answer_not_from_the_start(self):
        # (OpenRGB refuses for 40 s, answers, and shows the lights 50 s after that: inside 60 s of the first answer)
        self.boot([(90, self.mouse), (0, self.ram1), (0, self.ram2), (90, self.board)], up=40.0, wait=60.0)
        self.assertEqual(self.result["ended"], "done")
        self.assertGreaterEqual(self.clock.now, 90)

    def test_an_openrgb_that_never_answers_gives_up_after_the_same_time(self):
        self.boot([], up=1e9, wait=60.0)
        self.assertEqual(self.result["ended"], "deadline")
        self.assertEqual((self.result["done"], len(self.result["missing"])), (0, 4))
        self.assertGreaterEqual(self.clock.now, 60)
        self.assertLess(self.clock.now, 70)

    def test_the_pace_is_never_a_tight_loop(self):
        self.boot([(0, self.ram1)], wait=60.0)
        self.assertTrue(all(w >= 1.0 for w in self.stop.waits))
        self.assertLessEqual(len(self.rgb_calls()), 61)
        self.assertEqual(self.stop.waits[0], 1.0)
        self.assertEqual(self.stop.waits[-1], service_lights.BOOT_EVERY_LATE)     # (a bit slower after the first seconds)

    def rgb_calls(self):
        return range(self.rgb.calls)

    def test_somebody_signing_in_stops_it_at_once(self):
        gone = []

        def nobody():
            return self.clock.now < 3 or bool(gone.append(1))
        self.boot([(1, self.ram1), (1, self.ram2), (6, self.mouse), (6, self.board)], nobody_signed_in=nobody)
        self.assertEqual(self.result["ended"], "signed_in")
        self.assertEqual(self.result["done"], 2)
        self.assertEqual(self.result["missing"], [])            # (the app took over: nothing is "not found")
        self.assertEqual((self.mouse.sent, self.board.sent), ([], []))
        self.assertLess(self.clock.now, 5)

    def test_stopping_the_service_stops_it(self):
        stop = FakeStop(self.clock)
        stop.at = {3: stop.set}
        self.boot([(1, self.ram1), (1, self.ram2), (6, self.mouse), (6, self.board)], stop=stop)
        self.assertEqual(self.result["ended"], "stopped")
        self.assertEqual((self.mouse.sent, self.board.sent), ([], []))
        self.assertLess(self.clock.now, 5)

    def test_a_controller_whose_leds_changed_counts_as_dealt_with_but_not_as_set(self):
        self.entries[2]["colors"] = [[1, 1, 1]] * 7
        self.boot([(0, c) for c in self.everything])
        self.assertEqual(self.result["done"], 3)
        self.assertEqual(self.result["ended"], "done")
        self.assertEqual(self.mouse.sent, [])

    def test_every_call_to_openrgb_stays_bounded(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def hanging(port, timeout=1.0):
            gate.wait(30)
            raise OSError("never")
        t0 = time.monotonic()
        # (a real clock here: a hung library call costs `left` seconds at most, then the next look)
        n = service_lights.apply_boot(self.entries[:1], 1, connect=hanging, color=plain, wait=1.2, every=0.05, result=self.result)
        self.assertEqual(n, 0)
        self.assertLess(time.monotonic() - t0, 4.0)
        self.assertEqual(self.result["ended"], "deadline")

    def test_the_default_wait_is_about_a_minute(self):
        self.assertEqual(service_lights.BOOT_WAIT, 60.0)


class SwitchingOff(unittest.TestCase):
    def test_the_result_says_how_many_went_off_and_which_were_not_there(self):
        board = FakeController("Board", "I2C: bus 0", leds=2)
        result = {}
        ok = service_lights.switch_off([key(board), "Ghost mouse@HID: x"], 1, connect=lambda port: FakeClient([board]), color=plain,
                                       result=result)
        self.assertTrue(ok)
        self.assertEqual((result["planned"], result["done"], result["missing"]), (2, 1, ["Ghost mouse"]))
        self.assertEqual(board.sent, [[(0, 0, 0)] * 2])

    def test_nothing_planned_is_nothing_done(self):
        result = {}
        self.assertTrue(service_lights.switch_off([], 1, result=result))
        self.assertEqual((result["planned"], result["done"]), (0, 0))


class Kept(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.boot = {"at": 1796288860, "planned": 4, "done": 2, "missing": ["QCK Prism Cloth XL", "X870E"], "ended": "deadline"}
        self.off = {"at": 1796234460, "planned": 4, "done": 4, "missing": []}

    def test_nothing_kept_is_an_empty_result(self):
        self.assertEqual(service_lights.LastStore(self.dir).load(), {})

    def test_the_result_is_written_and_read_back_by_a_new_store(self):
        store = service_lights.LastStore(self.dir)
        store.save("boot", self.boot)
        store.save("shutdown", self.off)
        self.assertTrue((self.dir / service_lights.LAST_FILE).is_file())
        self.assertEqual(service_lights.LAST_FILE, "lights-last.json")
        again = service_lights.LastStore(self.dir).load()
        self.assertEqual(again, {"boot": self.boot, "shutdown": self.off})
        self.assertEqual(store.load(), again)

    def test_it_is_written_whole_and_renamed_into_place(self):
        store = service_lights.LastStore(self.dir)
        with mock.patch.object(service_lights.os, "replace", side_effect=OSError("disk full")), self.assertLogs("glowstage.service_lights", "WARNING"):
            store.save("boot", self.boot)
        self.assertEqual(store.load()["boot"], self.boot)           # (still in memory)
        self.assertFalse((self.dir / service_lights.LAST_FILE).exists())
        store.save("boot", self.boot)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [service_lights.LAST_FILE])      # (no .tmp left behind)

    def test_a_new_result_replaces_only_its_own_kind(self):
        store = service_lights.LastStore(self.dir)
        store.save("boot", self.boot)
        store.save("shutdown", self.off)
        store.save("boot", {**self.boot, "done": 4, "missing": []})
        got = service_lights.LastStore(self.dir).load()
        self.assertEqual((got["boot"]["done"], got["shutdown"]), (4, self.off))

    def test_a_file_that_is_not_a_result_is_none_not_a_crash(self):
        for text in ("", "not json", "[1]", '{"boot": 5}', '{"boot": {"at": "x"}}', '{"shutdown": {"at": 1, "planned": -1, "done": 0}}'):
            with self.subTest(text=text):
                (self.dir / service_lights.LAST_FILE).write_text(text, encoding="utf-8")
                self.assertEqual(service_lights.LastStore(self.dir).load(), {})
        (self.dir / service_lights.LAST_FILE).write_bytes(b"\xff\xfe\x00")
        self.assertEqual(service_lights.LastStore(self.dir).load(), {})

    def test_what_is_kept_is_plain_numbers_and_short_names(self):
        store = service_lights.LastStore(self.dir)
        store.save("boot", {"at": 5, "planned": 3, "done": 1, "missing": ["x" * 500] + [7] + ["n"] * 40, "ended": "deadline" * 10, "extra": 1})
        got = store.load()["boot"]
        self.assertEqual(len(got["missing"][0]), 80)
        self.assertLessEqual(len(got["missing"]), service_lights.MAX_NAMES)
        self.assertNotIn("extra", got)
        store.save("shutdown", "nonsense")
        store.save("weather", self.off)
        self.assertEqual(list(store.load()), ["boot"])

    def test_the_names_are_what_comes_before_the_place(self):
        self.assertEqual(service_lights.names_of({"B@I2C: x", "A name@HID: y", "No place"}), ["A name", "B", "No place"])


class InTheService(unittest.TestCase):
    """service.py: what the boot and the shutdown leave in the result, and what the pipe answers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.board = FakeController("Board", "I2C: bus 0", leds=4)
        self.ram = FakeController("RAM", "I2C: bus 1", leds=2)
        self.entries = [{"key": key(self.board), "colors": [[1, 2, 3]]}, {"key": key(self.ram), "colors": [[4, 5, 6]]},
                        {"key": "Mouse@HID: gone", "colors": [[9, 9, 9]]}]

    def service(self, plan, connect, **parts):
        win = FakeWin()
        win.any_session_signed_in = lambda: False
        svc = make_service(self.root, KeeperAt(port=6999), plan, win=win, lights_io={"connect": connect, "color": plain}, **parts)
        with self.assertLogs("glowstage.service", "ERROR"):          # (the pipe name is taken in these tests)
            svc.start()
        self.addCleanup(svc.stop)
        return svc

    def test_a_boot_that_ran_its_time_out_is_kept_with_the_names_of_what_was_missing(self):
        svc = self.service({"shutdown_off": [], "boot": []}, lambda port, timeout=1.0: FakeClient([self.board, self.ram]),
                           lights_boot={"wait": 0.3, "every": 0.01})
        svc._boot_lights(self.entries)
        got = svc.last.load()["boot"]
        self.assertEqual((got["planned"], got["done"], got["missing"], got["ended"]), (3, 2, ["Mouse"], "deadline"))
        self.assertAlmostEqual(got["at"], time.time(), delta=30)
        on_disk = json.loads((self.root / "Service" / service_lights.LAST_FILE).read_text(encoding="utf-8"))
        self.assertEqual(on_disk["boot"], got)

    def test_a_boot_cut_short_by_the_service_stopping_is_not_a_result(self):
        svc = self.service({"shutdown_off": [], "boot": []}, lambda port, timeout=1.0: FakeClient([]),
                           lights_boot={"wait": 30.0, "every": 0.01})
        svc._boot_stop.set()
        svc._boot_lights(self.entries)
        self.assertEqual(svc.last.load(), {})

    def test_the_shutdown_is_kept_too(self):
        svc = self.service({"shutdown_off": [key(self.board), "Mouse@HID: gone"], "boot": []},
                           lambda port, timeout=1.0: FakeClient([self.board]))
        svc.windows_shutting_down()
        svc.stop()
        got = svc.last.load()["shutdown"]
        self.assertEqual((got["planned"], got["done"], got["missing"]), (2, 1, ["Mouse"]))
        self.assertTrue((self.root / "Service" / service_lights.LAST_FILE).is_file())

    def test_a_result_that_cannot_be_kept_does_not_fail_the_shutdown(self):
        svc = self.service({"shutdown_off": [key(self.board)], "boot": []}, lambda port, timeout=1.0: FakeClient([self.board]))
        with mock.patch.object(svc.last, "save", side_effect=RuntimeError("odd")), self.assertLogs("glowstage.service", "ERROR"):
            svc.windows_shutting_down()
            svc.stop()
        self.assertEqual(self.board.sent, [[(0, 0, 0)] * 4])

    def test_a_service_that_starts_again_still_knows_the_last_result(self):
        self.test_the_shutdown_is_kept_too()
        again = self.service(None, lambda port, timeout=1.0: FakeClient([]))
        self.assertEqual(again.last.load()["shutdown"]["done"], 1)

    def requests(self, last):
        return Requests(FakeKeeper(), FakeInstaller(), FakeWatchdog(), OWN_EXE, version="1.2.3", last=last,
                        image_path=lambda pid: str(OWN_EXE))

    def ask(self, req, cmd):
        return json.loads(req.answer(json.dumps({"cmd": cmd}).encode(), Client(4242, 3)))

    def test_the_status_answer_carries_it_and_the_hello_too(self):
        store = service_lights.LastStore(self.root)
        store.save("boot", {"at": NOON, "planned": 4, "done": 2, "missing": ["QCK Prism Cloth XL"], "ended": "deadline"})
        req = self.requests(store)
        for cmd in ("status", "hello"):
            got = self.ask(req, cmd)
            self.assertTrue(got["ok"])
            self.assertEqual(got["lights"]["boot"]["missing"], ["QCK Prism Cloth XL"], cmd)

    def test_without_a_result_the_answers_are_as_they_were(self):
        for req in (self.requests(None), self.requests(service_lights.LastStore(self.root))):
            self.assertNotIn("lights", self.ask(req, "status"))
            self.assertEqual(self.ask(req, "hello"), {"ok": True, "watching": True})


class TheWindowHearsIt(unittest.TestCase):
    def setUp(self):
        self.old = servicelink._lights_last
        servicelink._lights_last = {}
        self.addCleanup(lambda: setattr(servicelink, "_lights_last", self.old))
        self.last = {"boot": {"at": NOON, "planned": 4, "done": 4, "missing": []}}

    def test_status_and_hello_leave_the_result_for_the_window(self):
        self.assertEqual(servicelink.lights_last(), {})
        with mock.patch.object(servicelink, "_request", return_value={"ok": True, "version": "1", "lights": self.last}):
            servicelink.status()
        self.assertEqual(servicelink.lights_last(), self.last)
        servicelink._lights_last = {}
        with mock.patch.object(servicelink, "_request", return_value={"ok": True, "watching": True, "lights": self.last}):
            self.assertTrue(servicelink.hello(beat=60.0))
        self.assertEqual(servicelink.lights_last(), self.last)

    def test_an_answer_without_it_or_no_answer_keeps_what_the_window_knew(self):
        servicelink._lights_last = dict(self.last)
        with mock.patch.object(servicelink, "_request", return_value={"ok": True, "watching": True}):
            servicelink.hello()
        with mock.patch.object(servicelink, "_request", return_value=None):
            self.assertFalse(servicelink.hello())
            self.assertIsNone(servicelink.status())
        self.assertEqual(servicelink.lights_last(), self.last)

    def test_asking_for_it_never_goes_to_the_service(self):
        with mock.patch.object(servicelink, "_request", side_effect=AssertionError("the pipe was touched")):
            servicelink.lights_last()

    def test_what_the_window_gets_is_a_copy(self):
        servicelink._lights_last = dict(self.last)
        servicelink.lights_last().clear()
        self.assertEqual(servicelink.lights_last(), self.last)


def draw(service_state):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"service": service_state}), capture_output=True,
                         text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheLineInSetup(unittest.TestCase):
    def state(self, **lights):
        return {"setup": True, "installed": True, "running": True, "lights": lights}

    def test_all_set_and_all_off(self):
        got = draw(self.state(boot={"at": NOON, "planned": 4, "done": 4, "missing": []},
                              shutdown={"at": NOON, "planned": 4, "done": 4, "missing": []}))
        self.assertEqual(got["last"], ["Before you signed in on 3 Dec: 4 of 4 lights set", "At the last shutdown: 4 lights off"])

    def test_some_that_were_not_found_are_named(self):
        got = draw(self.state(boot={"at": NOON, "planned": 4, "done": 2,
                                    "missing": ["SteelSeries QCK Prism Cloth XL", "X870E AORUS ELITE WIFI7"]}))
        self.assertEqual(got["last"], ["Before you signed in on 3 Dec: 2 of 4 lights set; not found: SteelSeries QCK Prism Cloth…, X870E AORUS ELITE WIFI7"])

    def test_none_set_and_a_long_list_is_cut_short(self):
        got = draw(self.state(boot={"at": NOON, "planned": 5, "done": 0, "missing": ["A", "B", "C", "D", "E"]},
                              shutdown={"at": NOON, "planned": 1, "done": 0, "missing": ["Mouse"]}))
        self.assertEqual(got["last"], ["Before you signed in on 3 Dec: 0 of 5 lights set; not found: A, B, C and 2 more",
                                       "At the last shutdown: 0 of 1 light off; not found: Mouse"])

    def test_one_light_is_a_light(self):
        got = draw(self.state(shutdown={"at": NOON, "planned": 1, "done": 1, "missing": []}))
        self.assertEqual(got["last"], ["At the last shutdown: 1 light off"])

    def test_without_a_result_or_a_running_service_there_is_no_such_line(self):
        for state in ({"setup": True, "installed": True, "running": True}, self.state(), self.state(boot=None),
                      self.state(boot={"at": NOON, "planned": 0, "done": 0, "missing": []}),
                      {"setup": True, "installed": True, "running": False, "lights": {"boot": {"at": NOON, "planned": 4, "done": 4, "missing": []}}},
                      {"setup": False, "installed": False, "running": False}, None):
            with self.subTest(state=state):
                self.assertEqual(draw(state)["last"], [])

    def test_the_other_line_about_the_service_stays(self):
        got = draw(self.state(boot={"at": NOON, "planned": 4, "done": 4, "missing": []}))
        self.assertEqual(len(got["hints"]), 2)
        self.assertIn("before you sign in", got["hints"][0])


if __name__ == "__main__":
    unittest.main()
