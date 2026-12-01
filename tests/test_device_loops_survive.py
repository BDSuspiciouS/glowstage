"""The loops that keep lights connected go on after something unexpected, and start again when the
network or OpenRGB wasn't ready: mDNS, Razer, the WLED sender, and OpenRGB's launch. Every device,
process and clock is a stub here."""

import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import servicelink, winutil
from glowstage.devices import discovery, openrgb_dev, wled
from glowstage.devices.openrgb_dev import OpenRGBProvider, openrgb_running
from glowstage.devices.razer_chroma import RazerChroma


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# ---- mDNS -----------------------------------------------------------------------------------------------------------

class FakeZeroconf:
    """A zeroconf module whose Zeroconf() fails the first `failures` times (no adapter has an address yet)."""

    def __init__(self, failures=0, error=RuntimeError("No interfaces to listen on (no adapter has an address)")):
        self.failures, self.error, self.made = failures, error, []
        outer = self

        class ServiceListener:
            pass

        class Zeroconf:
            def __init__(self):
                if outer.failures > 0:
                    outer.failures -= 1
                    raise outer.error
                self.closed = False
                outer.made.append(self)

            def close(self):
                self.closed = True

        class ServiceBrowser:
            def __init__(self, zc, service, listener):
                self.zc, self.service, self.listener = zc, service, listener

        self.ServiceListener, self.Zeroconf, self.ServiceBrowser = ServiceListener, Zeroconf, ServiceBrowser


class MdnsRetries(unittest.TestCase):
    def setUp(self):
        self.fake = FakeZeroconf(failures=2)
        patcher = mock.patch.dict(sys.modules, {"zeroconf": self.fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(discovery, "MDNS_RETRY", 0.03)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addresses = frozenset({"192.168.1.5"})
        patcher = mock.patch.object(discovery, "_local_addresses", lambda: self.addresses)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.d = discovery.Discovery(lambda found: None)
        self.d._by_service = {"_wled._tcp.local.": [], "_hue._tcp.local.": []}
        self.addCleanup(self.d.stop)

    def test_no_interfaces_at_first_is_not_the_end(self):
        self.assertFalse(self.d._start_mdns())          # (RuntimeError, not OSError: the thread used to die on it)
        self.assertIsNone(self.d._zc)

    def test_it_keeps_trying_until_an_adapter_has_an_address(self):
        threading.Thread(target=self.d._mdns_loop, daemon=True).start()
        self.assertTrue(wait_for(lambda: self.d._zc is not None), "mDNS was never started")
        self.assertEqual(len(self.fake.made), 1)
        self.assertEqual({b.service for b in self.d._browsers}, set(self.d._by_service))

    def test_other_errors_are_tried_again_too(self):
        self.fake.error = ValueError("odd")
        threading.Thread(target=self.d._mdns_loop, daemon=True).start()
        self.assertTrue(wait_for(lambda: self.d._zc is not None))

    def test_new_addresses_make_a_new_zeroconf_and_let_go_of_the_old_one(self):
        self.fake.failures = 0
        threading.Thread(target=self.d._mdns_loop, daemon=True).start()
        self.assertTrue(wait_for(lambda: len(self.fake.made) == 1))
        first = self.fake.made[0]
        self.addresses = frozenset({"192.168.1.5", "10.0.0.7"})      # (the Wi-Fi came up)
        self.assertTrue(wait_for(lambda: len(self.fake.made) == 2), "no new Zeroconf for the new addresses")
        self.assertTrue(first.closed)
        self.assertIs(self.d._zc, self.fake.made[1])

    def test_an_empty_answer_about_the_addresses_changes_nothing(self):
        self.fake.failures = 0
        threading.Thread(target=self.d._mdns_loop, daemon=True).start()
        self.assertTrue(wait_for(lambda: len(self.fake.made) == 1))
        self.addresses = frozenset()
        time.sleep(0.2)
        self.assertEqual(len(self.fake.made), 1)

    def test_stop_ends_the_retrying(self):
        self.fake.failures = 10 ** 6
        t = threading.Thread(target=self.d._mdns_loop, daemon=True)
        t.start()
        time.sleep(0.1)
        self.d.stop()
        t.join(2)
        self.assertFalse(t.is_alive())


# ---- Razer ----------------------------------------------------------------------------------------------------------

class RazerLoop(unittest.TestCase):
    def provider(self):
        self.heartbeats = 0
        self.changes = 0

        def changed():
            self.changes += 1

        p = RazerChroma({"on": True, "types": ["keyboard"]}, changed, lambda: None,
                        base="http://127.0.0.1:9", heartbeat=0.03, retry=0.03)
        self.addCleanup(p.stop)

        def register():
            p._uri = ("127.0.0.1", 9, "/session")

        def call(method, path, body=None, *a, **k):
            if path == "/heartbeat":
                self.heartbeats += 1
            return {}

        p._register, p.call, p._retry_refused = register, call, lambda: None
        return p

    def test_a_failing_sync_doesnt_end_the_thread(self):
        p = self.provider()
        real, calls = p._sync, []

        def sync():
            calls.append(1)
            if len(calls) <= 2:
                raise RuntimeError("something unexpected")
            return real()

        p._sync = sync
        p.start()
        self.assertTrue(wait_for(lambda: self.heartbeats >= 2), "the Razer loop ended after one exception")
        self.assertTrue(p._thread.is_alive())

    def test_a_failing_change_callback_doesnt_end_the_thread(self):
        p = self.provider()
        n = []

        def boom():
            n.append(1)
            if len(n) == 1:
                raise RuntimeError("the manager's callback failed")

        p.on_change = boom
        p._sync = lambda: True
        p.start()
        self.assertTrue(wait_for(lambda: self.heartbeats >= 2))
        self.assertTrue(p._thread.is_alive())

    def test_a_failing_end_of_session_when_switched_off_doesnt_end_the_thread(self):
        p = self.provider()
        p.settings["on"] = False
        ends = []

        def end():
            ends.append(1)
            raise RuntimeError("ending the session failed")

        p._end_session = end
        self.addCleanup(lambda: setattr(p, "_end_session", lambda: None))   # (before stop() ends the session)
        p.start()
        self.assertTrue(wait_for(lambda: len(ends) >= 1))
        p.settings["on"] = True
        p._wake.set()
        self.assertTrue(wait_for(lambda: self.heartbeats >= 1), "the loop is gone")
        self.assertTrue(p._thread.is_alive())


# ---- the WLED sender ------------------------------------------------------------------------------------------------

class WledSender(unittest.TestCase):
    def link(self):
        hub = SimpleNamespace(host="127.0.0.1", port=80, devices={"a": SimpleNamespace(online=True)})
        link = wled.WledLink(hub)
        self.addCleanup(link._sock.close)
        link.interval, link.keepalive, link.error_wait = 0.01, 0.03, 0.01
        link.frame = [(1, 2, 3)] * 4
        link.streamers = {"a"}
        return link

    def start(self, link):
        link._stop = stop = threading.Event()
        link._sender = threading.Thread(target=link._send_loop, args=(stop,), daemon=True)
        link._sender.start()
        self.addCleanup(stop.set)
        return stop

    def test_an_error_that_is_not_an_oserror_doesnt_end_the_sender(self):
        link = self.link()
        sent = []

        def send(colors):
            sent.append(1)
            if len(sent) == 1:
                raise RuntimeError("a bad frame")

        link._send = send
        self.start(link)
        self.assertTrue(wait_for(lambda: len(sent) >= 3), "the sender ended after one exception")
        self.assertTrue(link._sender.is_alive())

    def test_when_the_thread_ends_anyway_a_new_one_can_start(self):
        link = self.link()

        def send(colors):
            raise SystemExit      # (not an Exception: nothing in the loop catches it)

        link._send = send
        self.start(link)
        self.assertTrue(wait_for(lambda: link._sender is None), "_sender stays set after the thread ended")


# ---- OpenRGB: tasklist, taskkill and the launch back-off ------------------------------------------------------------

class Processes(unittest.TestCase):
    def test_tasklist_has_a_timeout_and_a_hang_means_dont_know(self):
        seen = {}

        def run(cmd, **kw):
            seen.update(kw)
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

        with mock.patch.object(openrgb_dev.subprocess, "run", run):
            self.assertFalse(openrgb_running())
        self.assertEqual(seen.get("timeout"), 10)

    def test_tasklist_still_reads_its_answer(self):
        done = SimpleNamespace(stdout='"OpenRGB.exe","123"\n')
        with mock.patch.object(openrgb_dev.subprocess, "run", lambda *a, **k: done):
            self.assertTrue(openrgb_running())

    def test_kill_has_a_timeout_and_a_hang_doesnt_stop_it(self):
        calls = []

        def run(cmd, **kw):
            calls.append((cmd[0], kw.get("timeout")))
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

        p = OpenRGBProvider({"port": 6742}, lambda: None)
        with mock.patch.object(openrgb_dev.subprocess, "run", run), \
                mock.patch.object(servicelink, "available", lambda: False), \
                mock.patch.object(winutil, "openrgb_task_command", lambda: None):
            p.kill()
        self.assertIn(("taskkill", 10), calls)
        self.assertTrue(all(t == 10 for _, t in calls))


class FakeWake:
    """Stands in for the provider's wake event: every wait is `step` seconds of a clock that the test owns."""

    def __init__(self, clock, stop, rounds, step):
        self.clock, self.stop, self.rounds, self.step, self.n = clock, stop, rounds, step, 0

    def wait(self, timeout=None):
        self.n += 1
        self.clock.t += self.step
        if self.n >= self.rounds:
            self.stop.set()

    def clear(self):
        pass

    def set(self):
        pass


class Clock:
    t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class LaunchBackoff(unittest.TestCase):
    EXE = Path("C:/stub/OpenRGB.exe")

    def setUp(self):
        self.clock = Clock()
        self.settings = {"auto_launch": True, "elevated": False, "path": "", "port": 6742}
        self.p = OpenRGBProvider(self.settings, lambda: None)
        self.starts = []
        patches = [
            mock.patch.object(openrgb_dev, "time", self.clock),
            mock.patch.object(self.p, "exe_path", lambda: self.EXE),
            mock.patch.object(self.p, "_try_connect", lambda: False),
            mock.patch.object(self.p, "_choose_port", lambda: None),
            mock.patch.object(self.p, "_detect_fan_leds", lambda: None),
            mock.patch.object(openrgb_dev, "openrgb_running", lambda: False),
            mock.patch.object(OpenRGBProvider, "_services_copy", staticmethod(lambda exe: False)),
            mock.patch.object(openrgb_dev.subprocess, "Popen", lambda *a, **k: self.starts.append(self.clock.t)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def run_for(self, seconds, step=5):
        self.p._wake = FakeWake(self.clock, self.p._stop, seconds // step, step)
        self.p._run()

    def test_an_openrgb_that_started_and_went_is_started_again_slower_each_time(self):
        t0 = self.clock.t
        self.run_for(1500)
        gaps = [round(b - a) for a, b in zip(self.starts, self.starts[1:])]
        self.assertGreaterEqual(len(self.starts), 4, self.starts)
        self.assertEqual(self.starts[0] - t0, 0)
        self.assertGreater(gaps[0], 45)                     # (it gets its 45 s to start and be found, plus the first wait)
        self.assertLess(gaps[0], gaps[1])
        self.assertLessEqual(gaps[-1], 45 + 300 + 5)

    def test_a_failed_launch_through_the_service_is_tried_again(self):
        attempts = []

        def launch(elevated=False):
            attempts.append(self.clock.t)
            raise OSError("Glowstage Service couldn't start OpenRGB: it isn't running")

        self.p.launch = launch
        self.run_for(900)
        self.assertGreaterEqual(len(attempts), 3, attempts)
        gaps = [b - a for a, b in zip(attempts, attempts[1:])]
        self.assertEqual(gaps, sorted(gaps))
        self.assertGreaterEqual(gaps[0], 30)

    def test_a_cancelled_prompt_is_not_asked_again(self):
        attempts = []

        def launch(elevated=False):
            attempts.append(self.clock.t)
            raise PermissionError("cancelled")

        self.p.launch = launch
        self.run_for(3000)
        self.assertEqual(len(attempts), 1)

    def test_a_start_that_needed_a_windows_prompt_is_not_repeated_by_itself(self):
        # (an OpenRGB that keeps stopping must not bring the administrator prompt back every few minutes)
        self.settings["elevated"] = True
        prompts = []

        def elevated(exe, args, port):
            self.p._asking()
            prompts.append(self.clock.t)

        with mock.patch.object(self.p, "_launch_elevated", elevated), mock.patch.object(self.p, "on_change", lambda: None):
            self.run_for(1500)
        self.assertEqual(len(prompts), 1)

    def test_a_start_through_the_scheduled_task_without_a_prompt_is_tried_again(self):
        self.settings["elevated"] = True
        starts = []
        with mock.patch.object(self.p, "_launch_elevated", lambda exe, args, port: starts.append(self.clock.t)):
            self.run_for(1500)
        self.assertGreaterEqual(len(starts), 3)

    def test_a_connection_starts_the_back_off_over(self):
        self.p._plan_retry()
        self.p._plan_retry()
        self.assertEqual(self.p._tries, 2)
        fake_client = SimpleNamespace(devices=[])
        names = {"OpenRGBClient": lambda *a, **k: fake_client, "OpenRGBDisconnected": OSError,
                 "ModeColors": object, "RGBColor": object}
        with mock.patch.dict(openrgb_dev.__dict__, names):      # (so that nothing imports the real library)
            self.p._try_connect = OpenRGBProvider._try_connect.__get__(self.p)
            self.assertTrue(self.p._try_connect())
        self.assertEqual((self.p._tries, self.p._retry_at), (0, 0.0))


if __name__ == "__main__":
    unittest.main()
