"""Glowstage Service starts a frozen Glowstage again. An app that promises a heartbeat (hello with "beat") and goes
silent for five minutes while it still runs is ended and started again, as after a crash. Fake clocks, fake processes
and a fake winsvc only: no real process is ever ended here."""

import ctypes
import threading
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import service, servicelink, winsvc
from glowstage.app import App
from glowstage.service import Client, Requests, ServiceError, Watchdog

OWN_EXE = Path(r"C:\Program Files\Glowstage\Glowstage.exe")
IMAGE = str(OWN_EXE)
SESSION = 3


class World:
    """The processes of a fake Windows: pid -> (image, created, alive), and the ones that were ended."""

    def __init__(self):
        self.procs = {}
        self.ended = []
        self.refuse = False

    def end(self, pid, same, wait_seconds=0):
        if pid not in self.procs or not self.procs[pid][2]:
            return "other"
        image, created, _ = self.procs[pid]
        if not same(image, created):
            return "other"
        if self.refuse:
            return "failed"
        self.ended.append(pid)
        self.procs[pid] = (image, created, False)
        return "ended"


class Heartbeat(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0]
        self.world = World()
        self.started, self.active, self.shutting = [], True, False
        self.wd = Watchdog(lambda s, a: self.started.append((s, a)) or 99, wait=lambda pid, cancel: cancel.wait(30) and None,
                           session_active=lambda s: self.active, shutting_down=lambda: self.shutting,
                           now=lambda: self.clock[0], delay=0, end=self.world.end, clock=lambda: 1_800_000_000.9)
        self.addCleanup(self.wd.stop)

    def run_app(self, pid=10, created=555, image=IMAGE, beat=60, session=SESSION):
        self.world.procs[pid] = (image, created, True)
        self.assertTrue(self.wd.watch(pid, session, beat=beat, image=image, created=created))

    def hello(self, pid=10, created=555, beat=60):
        self.wd.watch(pid, SESSION, beat=beat, image=IMAGE, created=created)

    def advance(self, seconds, step=15.0, hello_every=None, pid=10):
        """Time goes by in the service's check steps; the app says hello every `hello_every` seconds when given."""
        done, since = 0.0, 0.0
        acted = []
        while done < seconds:
            self.clock[0] += step
            done += step
            since += step
            if hello_every and since >= hello_every:
                self.hello(pid)
                since = 0.0
            acted += self.wd.check()
        return acted

    # -- silence ------------------------------------------------------------------------------------

    def test_silence_over_five_minutes_ends_it_once_and_starts_it_again(self):
        self.run_app()
        self.assertEqual(self.advance(285), [])
        self.assertEqual(self.started, [])
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            self.assertEqual(self.advance(30), [10])
        self.assertTrue(any("frozen" in line and "pid 10" in line for line in logs.output))
        self.assertEqual(self.world.ended, [10])
        self.assertEqual(self.started, [(SESSION, ["--minimized", "--restarted=frozen@1800000000"])])
        self.assertEqual(self.advance(900), [])                       # (nothing watched any more: no second end)
        self.assertEqual(self.world.ended, [10])
        self.assertEqual(len(self.started), 1)
        self.assertFalse(self.wd.is_watching(10))

    def test_hellos_in_time_do_nothing(self):
        self.run_app()
        self.assertEqual(self.advance(3600, hello_every=60), [])
        self.assertEqual((self.world.ended, self.started), ([], []))
        self.assertTrue(self.wd.is_watching(10))

    def test_a_late_hello_before_the_limit_keeps_it_alive(self):
        self.run_app()
        self.advance(285)
        self.hello()
        self.assertEqual(self.advance(285), [])
        self.assertEqual(self.world.ended, [])

    def test_a_bye_ends_the_watch(self):
        self.run_app()
        self.advance(200)
        self.wd.unwatch(10)
        self.assertEqual(self.advance(900), [])
        self.assertEqual((self.world.ended, self.started), ([], []))

    def test_a_process_that_ends_by_itself_is_handled_as_before(self):
        wd = Watchdog(lambda s, a: self.started.append((s, a)) or 99, wait=lambda pid, cancel: 0xC0000005,
                      session_active=lambda s: True, now=lambda: self.clock[0], delay=0, end=self.world.end, clock=lambda: 1_800_000_000.9)
        cancel = threading.Event()
        wd._watched[10] = (SESSION, cancel)
        wd._beats[10] = service.Beat(60.0, self.clock[0], IMAGE, 555)
        wd._run(10, SESSION, cancel)
        self.assertEqual(self.started, [(SESSION, ["--minimized", "--restarted=crash@1800000000"])])
        self.assertEqual(wd._beats, {})
        self.clock[0] += 1000
        self.assertEqual(wd.check(), [])
        self.assertEqual(self.world.ended, [])

    # -- sleep and sessions -------------------------------------------------------------------------

    def test_a_gap_in_the_services_clock_is_a_sleep_not_a_freeze(self):
        self.run_app()
        self.advance(60, hello_every=60)
        self.clock[0] += 3 * 3600               # (the PC slept: the next look comes hours later)
        with self.assertLogs("glowstage.service", "INFO"):
            self.assertEqual(self.wd.check(), [])
        self.assertEqual((self.world.ended, self.started), ([], []))
        self.assertEqual(self.advance(285), [])                  # (the timers started over at the wake-up)
        self.assertEqual(self.world.ended, [])
        self.assertEqual(self.advance(30), [10])                 # (and a real silence after that still counts)

    def test_a_gap_over_45_seconds_starts_the_timers_over_and_45_does_not(self):
        self.run_app()
        self.wd.check()
        self.clock[0] += 45
        self.wd.check()
        self.assertEqual(self.wd._beats[10].last, 1000.0)        # (45 s between two looks: nothing special)
        self.clock[0] += 46
        self.wd.check()
        self.assertEqual(self.wd._beats[10].last, self.clock[0])

    def test_a_session_changing_state_starts_the_timers_over(self):
        self.run_app()
        self.advance(270)
        self.wd.timers_start_over("a session changed state")
        self.assertEqual(self.advance(285), [])
        self.assertEqual(self.advance(30), [10])

    def test_the_host_starts_the_timers_over_for_lock_unlock_connect_and_disconnect_but_not_logoff(self):
        self.run_app()
        svc = service.Service(Path("unused"), r"\\.\pipe\Glowstage.Test.None", Path("unused"), win=SimpleNamespace(),
                              own_exe=OWN_EXE, watchdog=self.wd)
        svc.watchdog = self.wd                       # (start() sets it)
        host = service.Host(svc, SimpleNamespace())
        for event in (1, 2, 3, 4, 5, 7, 8):          # (console/remote connect and disconnect, logon, lock, unlock)
            self.advance(270)
            host.on_control(winsvc.SERVICE_CONTROL_SESSIONCHANGE, event, SESSION)
            self.assertEqual(self.advance(285), [], event)
            self.hello()
        host.on_control(winsvc.SERVICE_CONTROL_SESSIONCHANGE, winsvc.WTS_SESSION_LOGOFF, SESSION)
        self.assertFalse(self.wd.is_watching(10))
        self.assertEqual(self.world.ended, [])

    # -- who promises, who is the same process ------------------------------------------------------

    def test_an_older_app_without_a_beat_is_never_ended(self):
        self.world.procs[10] = (IMAGE, 555, True)
        self.assertTrue(self.wd.watch(10, SESSION))
        self.assertEqual(self.advance(7200), [])
        self.assertEqual((self.world.ended, self.started), ([], []))
        self.assertTrue(self.wd.is_watching(10))

    def test_a_reused_pid_is_never_ended(self):
        for image, created in ((r"C:\Windows\notepad.exe", 555), (IMAGE, 777), (None, 555)):
            with self.subTest(image=image, created=created):
                self.setUp()
                self.run_app()
                self.world.procs[10] = (image, created, True)    # (the pid now belongs to another process)
                self.advance(310)
                self.assertEqual(self.world.ended, [])
                self.assertEqual(self.started, [])
                self.assertFalse(self.wd.is_watching(10))        # (and it isn't looked at again)

    def test_a_process_that_is_gone_is_neither_ended_nor_replaced(self):
        self.run_app()
        self.world.procs[10] = (IMAGE, 555, False)
        self.advance(310)
        self.assertEqual((self.world.ended, self.started), ([], []))

    def test_an_end_that_fails_starts_nothing_and_is_tried_again_after_another_silence(self):
        self.run_app()
        self.world.refuse = True
        with self.assertLogs("glowstage.service", "ERROR"):
            self.advance(310)
        self.assertEqual(self.started, [])
        self.assertTrue(self.wd.is_watching(10))
        self.world.refuse = False
        self.assertEqual(self.advance(270), [])
        self.assertEqual(self.advance(45), [10])
        self.assertEqual(len(self.started), 1)

    def test_a_new_hello_from_another_process_with_the_same_pid_replaces_the_old_one(self):
        self.run_app(created=555)
        self.advance(200)
        self.world.procs[10] = (IMAGE, 888, True)
        self.hello(created=888)
        self.assertEqual(self.advance(255), [])                  # (its own five minutes, from its own hello)
        self.assertEqual(self.advance(60), [10])

    # -- the limits ---------------------------------------------------------------------------------

    def test_these_restarts_count_towards_three_per_ten_minutes(self):
        self.wd._restarts[SESSION] = deque([self.clock[0], self.clock[0]])      # (two crashes just now)
        self.run_app(pid=10)
        self.run_app(pid=11)
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            self.assertEqual(self.advance(315), [10])
        self.assertTrue(any("leaving it" in line for line in logs.output))
        self.assertEqual(self.world.ended, [10])                 # (the fourth is left alone: it isn't ended for nothing)
        self.assertEqual(len(self.started), 1)

    def test_five_frozen_copies_at_once_end_three(self):
        for pid in range(20, 25):
            self.run_app(pid=pid)
        with self.assertLogs("glowstage.service", "ERROR"):
            self.assertEqual(self.advance(315), [20, 21, 22])
        self.assertEqual(len(self.started), 3)
        self.assertEqual(self.world.ended, [20, 21, 22])

    def test_the_count_forgets_restarts_after_ten_minutes(self):
        self.wd._restarts[SESSION] = deque([self.clock[0]] * 3)
        self.run_app()
        self.clock[0] += 601
        self.wd._last_check = self.clock[0] - 15
        self.wd.timers_start_over()
        self.assertEqual(self.advance(310), [10])

    def test_nothing_while_windows_shuts_down(self):
        self.run_app()
        self.wd.shutdown = True
        self.assertEqual(self.advance(900), [])
        self.wd.shutdown = False
        self.shutting = True
        self.assertEqual(self.advance(900), [])
        self.assertEqual((self.world.ended, self.started), ([], []))

    def test_nothing_with_nobody_signed_in_and_the_time_starts_when_somebody_is(self):
        self.run_app()
        self.active = False
        self.assertEqual(self.advance(900), [])
        self.assertEqual((self.world.ended, self.started), ([], []))
        self.active = True
        self.assertEqual(self.advance(240), [])                  # (it wasn't silent while nobody was there to see it)
        self.assertEqual(self.advance(90), [10])

    def test_a_bye_that_comes_first_wins(self):
        self.run_app()
        self.advance(270)
        real_end = self.world.end

        def bye_then_end(pid, same, wait_seconds=0):
            return real_end(pid, same)
        self.wd.end = bye_then_end
        self.wd.unwatch(10)
        self.assertEqual(self.advance(60), [])
        self.assertEqual(self.world.ended, [])

    # -- the check loop -----------------------------------------------------------------------------

    def test_the_heartbeat_thread_checks_until_the_watchdog_stops(self):
        seen = threading.Event()
        with mock.patch.object(self.wd, "check", side_effect=lambda: seen.set() or []) as check:
            self.wd.start_heartbeat(every=0.01)
            self.wd.start_heartbeat(every=0.01)                  # (once)
            self.assertTrue(seen.wait(5))
            self.assertEqual([t.name for t in threading.enumerate()].count("heartbeat"), 1)
            self.wd.stop()
            n = check.call_count
        self.assertFalse(any(t.name == "heartbeat" for t in threading.enumerate()))
        self.assertGreaterEqual(n, 1)

    def test_a_check_that_raises_does_not_end_the_loop(self):
        seen = threading.Event()
        calls = []

        def boom():
            calls.append(1)
            if len(calls) >= 2:
                seen.set()
            raise RuntimeError("x")
        with mock.patch.object(self.wd, "check", side_effect=boom), self.assertLogs("glowstage.service", "ERROR"):
            self.wd.start_heartbeat(every=0.01)
            self.assertTrue(seen.wait(5))
            self.wd.stop()

    def test_the_constants(self):
        self.assertEqual((service.SILENT_AFTER, service.CHECK_EVERY, service.CLOCK_GAP, service.MAX_BEAT), (300.0, 15.0, 45.0, 600))
        self.assertGreater(service.SILENT_AFTER, 4 * App.HELLO_EVERY)       # (several hellos can be missed)


# ---- the hello with a beat -------------------------------------------------------------------------------

class RecordingWatchdog:
    def __init__(self):
        self.calls = []

    def watch(self, pid, session, **kw):
        self.calls.append((pid, session, kw))
        return True


class HelloRequests(unittest.TestCase):
    def setUp(self):
        self.wd = RecordingWatchdog()
        self.created = {4242: 123456789}
        self.req = Requests(SimpleNamespace(), SimpleNamespace(), self.wd, OWN_EXE,
                            image_path=lambda pid: {4242: IMAGE, 77: r"C:\Python312\pythonw.exe"}.get(pid),
                            created=lambda pid: self.created.get(pid))
        self.client = Client(4242, SESSION)

    def ask(self, request, client=None):
        import json
        return json.loads(self.req.answer(json.dumps(request).encode(), client or self.client))

    def test_a_hello_with_a_beat_is_watched_for_a_freeze_as_the_process_it_is(self):
        self.assertEqual(self.ask({"cmd": "hello", "beat": 60}), {"ok": True, "watching": True})
        self.assertEqual(self.wd.calls, [(4242, SESSION, {"beat": 60.0, "image": IMAGE, "created": 123456789})])

    def test_a_hello_without_a_beat_is_watched_for_a_crash_only(self):
        self.assertEqual(self.ask({"cmd": "hello"}), {"ok": True, "watching": True})
        self.assertEqual(self.wd.calls, [(4242, SESSION, {})])

    def test_a_beat_is_a_positive_number_of_at_most_600(self):
        for good in (1, 0.5, 60, 60.0, 600):
            self.wd.calls.clear()
            self.assertTrue(self.ask({"cmd": "hello", "beat": good})["ok"], good)
            self.assertEqual(self.wd.calls[0][2]["beat"], float(good))
        for bad in (0, -1, -0.1, 600.5, 601, 10 ** 9, "60", "", None, True, False, [60], {"a": 1}, float("inf"), float("nan")):
            self.wd.calls.clear()
            got = self.ask({"cmd": "hello", "beat": bad})
            self.assertFalse(got["ok"], bad)
            self.assertIn("beat", got["error"])
            self.assertEqual(self.wd.calls, [], "a bad beat is not watched at all")

    def test_a_beat_from_another_program_is_not_watched(self):
        self.assertEqual(self.ask({"cmd": "hello", "beat": 60}, Client(77, SESSION)), {"ok": True, "watching": False})
        self.assertEqual(self.wd.calls, [])

    def test_when_the_start_time_cant_be_read_it_is_never_ended_for_silence(self):
        self.created.clear()
        with self.assertLogs("glowstage.service", "WARNING"):
            self.assertTrue(self.ask({"cmd": "hello", "beat": 60})["watching"])
        self.assertEqual(self.wd.calls, [(4242, SESSION, {})])

    def test_through_a_real_watchdog_a_hello_every_minute_keeps_it_and_silence_ends_it(self):
        clock, world, started = [50.0], World(), []
        world.procs[4242] = (IMAGE, 123456789, True)
        wd = Watchdog(lambda s, a: started.append((s, a)), wait=lambda pid, cancel: cancel.wait(30) and None,
                      session_active=lambda s: True, now=lambda: clock[0], delay=0, end=world.end)
        self.addCleanup(wd.stop)
        req = Requests(SimpleNamespace(), SimpleNamespace(), wd, OWN_EXE, image_path=lambda pid: IMAGE,
                       created=lambda pid: 123456789)
        for step in range(1, 241):               # (an hour: a check every 15 s, a hello every minute)
            clock[0] += 15
            if step % 4 == 0:
                self.assertTrue(json_ok(req, self.client))
            wd.check()
        self.assertEqual(world.ended, [])
        for _ in range(21):                      # (then nothing for 315 s)
            clock[0] += 15
            wd.check()
        self.assertEqual(world.ended, [4242])
        self.assertEqual(len(started), 1)


def json_ok(req, client):
    import json
    return json.loads(req.answer(b'{"cmd":"hello","beat":60}', client))["watching"]


# ---- the app says it ----------------------------------------------------------------------------------

class AppHello(unittest.TestCase):
    def test_the_apps_hello_carries_its_interval_as_the_beat(self):
        sent = []

        def request(payload, limit):
            sent.append(payload)
            return {"ok": True}
        stub = SimpleNamespace(_said_bye=False, HELLO_EVERY=App.HELLO_EVERY)

        class Wake(threading.Event):
            def wait(self, timeout=None):
                stub._said_bye = True           # (one round: the loop ends at the next turn)
                return True
        with mock.patch.object(servicelink, "available", return_value=True), \
                mock.patch.object(servicelink, "_request", request):
            App._say_hello_now_and_then(stub, Wake())
        self.assertEqual(sent, [{"cmd": "hello", "beat": 60.0}])
        self.assertEqual(App.HELLO_EVERY, 60.0)

    def test_hello_without_a_beat_is_the_old_request(self):
        sent = []
        with mock.patch.object(servicelink, "_request", lambda payload, limit: sent.append(payload) or {"ok": True}):
            self.assertTrue(servicelink.hello())
            self.assertTrue(servicelink.hello(beat=30))
        self.assertEqual(sent, [{"cmd": "hello"}, {"cmd": "hello", "beat": 30}])


# ---- winsvc: ending a process only when it is the one that was seen ------------------------------------

class EndProcessIf(unittest.TestCase):
    def kernel(self, *, image=IMAGE, created=555, open_fails=None, exited=False, terminate_ok=True, dies=True):
        log = []

        def open_process(access, inherit, pid):
            log.append(("open", pid, access))
            if open_fails:
                ctypes.set_last_error(open_fails)
                return None
            return 8

        def query(h, flags, buf, size):
            buf.value = image
            return 1

        def times(h, c, e, k, u):
            c._obj[0] = created
            return 1

        waits = iter([0 if exited else 0x102] + ([0] if dies else [0x102]))
        return log, SimpleNamespace(
            OpenProcess=open_process, CloseHandle=lambda h: log.append(("close", h)) or 1,
            QueryFullProcessImageNameW=query, GetProcessTimes=times,
            WaitForSingleObject=lambda h, ms: next(waits, 0x102),
            TerminateProcess=lambda h, code: log.append(("terminate", h, code)) or int(terminate_ok))

    def run_it(self, same, **kw):
        log, k = self.kernel(**kw)
        with mock.patch.object(winsvc, "dlls", return_value=SimpleNamespace(kernel32=k)):
            return winsvc.end_process_if(5, same, wait_seconds=0), log

    def test_the_same_process_is_ended_with_the_rights_it_needs(self):
        seen = []
        result, log = self.run_it(lambda image, created: seen.append((image, created)) or True)
        self.assertEqual(result, "ended")
        self.assertEqual(seen, [(IMAGE, 555)])
        want = winsvc.PROCESS_TERMINATE | winsvc.SYNCHRONIZE | winsvc.PROCESS_QUERY_LIMITED_INFORMATION
        self.assertEqual(log[0], ("open", 5, want))
        self.assertIn(("terminate", 8, 1), log)
        self.assertEqual(log[-1], ("close", 8))

    def test_another_process_with_that_pid_is_not_touched(self):
        result, log = self.run_it(lambda image, created: False)
        self.assertEqual(result, "other")
        self.assertFalse(any(c[0] == "terminate" for c in log))
        self.assertEqual(log[-1], ("close", 8))

    def test_a_process_that_ended_already_is_not_touched(self):
        result, log = self.run_it(lambda image, created: True, exited=True)
        self.assertEqual(result, "other")
        self.assertFalse(any(c[0] == "terminate" for c in log))

    def test_no_such_pid_is_other_and_no_access_is_a_failure(self):
        self.assertEqual(self.run_it(lambda i, c: True, open_fails=87)[0], "other")
        self.assertEqual(self.run_it(lambda i, c: True, open_fails=5)[0], "failed")

    def test_a_refused_or_slow_end_is_a_failure(self):
        self.assertEqual(self.run_it(lambda i, c: True, terminate_ok=False)[0], "failed")
        self.assertEqual(self.run_it(lambda i, c: True, dies=False)[0], "failed")


if __name__ == "__main__":
    unittest.main()
