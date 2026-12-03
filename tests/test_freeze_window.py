"""The freeze of 2026-12-01: a window that had been in the tray a while was opened, and the whole app froze. Opening it
set pywebview's `on_top` from the tray's thread: a property set through pythonnet keeps Python's lock while it waits
for the window's thread, and that thread needed Python just then. Now the window is raised with plain Win32 calls,
opened from a thread of its own, Quit gets there even with a stuck window, Glowstage Service hears a hello again
every minute (one that started again since has forgotten this copy), and at shutdown the lights don't wait for it."""

import inspect
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import app as app_module, tray as tray_module, winutil
from glowstage.app import App


class Raising(unittest.TestCase):
    def test_the_window_is_raised_without_on_top(self):
        src = inspect.getsource(App.show_window)
        self.assertNotIn("on_top =", src)
        self.assertIn("winutil.bring_to_front()", src)

    def test_bring_to_front_asks_the_window_without_waiting_for_it(self):
        calls = []

        class User32:
            def __init__(self):
                self.SetWindowPos = lambda *a: calls.append(("pos", a[1].value if hasattr(a[1], "value") else a[1], a[-1]))
                self.SetForegroundWindow = lambda h: calls.append(("front", h))
                self.SetWindowPos.argtypes = None
        fake = User32()
        with mock.patch.object(winutil, "_own_window", return_value=1234), \
                mock.patch.object(winutil.ctypes, "WinDLL", return_value=fake):
            self.assertTrue(winutil.bring_to_front())
        flags = [c[2] for c in calls if c[0] == "pos"]
        self.assertEqual(len(flags), 2)
        self.assertTrue(all(f & winutil.SWP_ASYNCWINDOWPOS for f in flags))     # (posted: never waits for the window's thread)
        self.assertEqual(calls[-1], ("front", 1234))

    def test_no_window_yet_is_no_error(self):
        with mock.patch.object(winutil, "_own_window", return_value=0):
            self.assertFalse(winutil.bring_to_front())

    def test_the_tray_and_a_second_start_open_the_window_from_a_thread_of_their_own(self):
        self.assertIn("show_window_soon", inspect.getsource(tray_module.Tray._items))
        self.assertIn("show_window_soon()", inspect.getsource(app_module.main))
        shown, where = threading.Event(), []
        fake = SimpleNamespace(show_window=lambda: (where.append(threading.current_thread()), shown.set()))
        App.show_window_soon(fake)
        self.assertTrue(shown.wait(2))
        self.assertIsNot(where[0], threading.current_thread())


class QuitWithAStuckWindow(unittest.TestCase):
    def test_quit_never_waits_for_the_window_and_ends_glowstage_when_it_doesnt_close(self):
        release = threading.Event()
        stopped, ended = [], threading.Event()
        fake = App.__new__(App)
        fake._quitting, fake._said_bye, fake._window_closed = False, False, threading.Event()
        fake.window = SimpleNamespace(destroy=lambda: release.wait(5))          # (a window whose thread is stuck)
        fake.manager = SimpleNamespace(stop=lambda: stopped.append(1))
        with mock.patch.object(App, "QUIT_GIVE_UP", 0.2), mock.patch.object(app_module, "FROZEN", False), \
                mock.patch.object(app_module.os, "_exit", lambda code: ended.set()), \
                mock.patch.object(app_module.logging, "shutdown"):
            t0 = time.monotonic()
            fake.quit()
            self.assertLess(time.monotonic() - t0, 0.5)                          # (the tray's thread is free at once)
            self.assertTrue(ended.wait(3))
        release.set()
        self.assertEqual(stopped, [1])                                           # (the lights were put to rest first)

    def test_a_window_that_closes_ends_nothing_by_force(self):
        ended = []
        fake = App.__new__(App)
        fake._quitting, fake._said_bye, fake._window_closed = False, False, threading.Event()
        fake.window = SimpleNamespace(destroy=fake._window_closed.set)
        with mock.patch.object(App, "QUIT_GIVE_UP", 0.2), mock.patch.object(app_module, "FROZEN", False), \
                mock.patch.object(app_module.os, "_exit", lambda code: ended.append(code)):
            fake.quit()
            time.sleep(0.5)
        self.assertEqual(ended, [])


class Service:
    def __init__(self, slow_bye=0.0):
        self.calls, self.slow_bye = [], slow_bye
        self.lock = threading.Lock()

    def install(self, test):
        for name, fn in (("available", lambda: True), ("hello", self.hello), ("bye", self.bye)):
            p = mock.patch.object(app_module.servicelink, name, fn)
            p.start()
            test.addCleanup(p.stop)
        p = mock.patch.object(app_module, "FROZEN", True)
        p.start()
        test.addCleanup(p.stop)
        return self

    def hello(self, beat=None):
        with self.lock:
            self.calls.append(("hello", time.monotonic()))
        return True

    def bye(self):
        time.sleep(self.slow_bye)
        with self.lock:
            self.calls.append(("bye", time.monotonic()))
        return True


def fresh_app():
    a = App.__new__(App)
    a._quitting, a._said_bye, a._windows_shutdown, a.window = False, False, False, None
    return a


class HelloAgain(unittest.TestCase):
    def test_hello_again_every_little_while_and_never_after_the_bye(self):
        svc = Service().install(self)
        a = fresh_app()
        with mock.patch.object(App, "HELLO_EVERY", 0.05):
            a._say_hello()
            time.sleep(0.3)
            a._say_bye()
            n = len(svc.calls)
            time.sleep(0.3)
        kinds = [k for k, _ in svc.calls]
        self.assertGreaterEqual(kinds.count("hello"), 3)        # (a service that started again since hears it again)
        self.assertEqual(kinds[-1], "bye")
        self.assertEqual(len(svc.calls), n)                     # (nothing after the bye: that would make the quit a crash)

    def test_saying_hello_twice_runs_one_loop(self):
        svc = Service().install(self)
        a = fresh_app()
        with mock.patch.object(App, "HELLO_EVERY", 5.0):
            a._say_hello()
            time.sleep(0.1)
            a._say_hello()                                      # (wakes the loop that runs: one more hello, not a second loop)
            time.sleep(0.2)
            a._said_bye = True
            a._hello_loop[1].set()
        self.assertEqual([k for k, _ in svc.calls], ["hello", "hello"])


class ShutdownLightsFirst(unittest.TestCase):
    def test_the_lights_go_off_without_waiting_for_a_slow_service(self):
        svc = Service(slow_bye=1.5).install(self)
        a = fresh_app()
        off = []
        a.config = mock.MagicMock()
        a.config.__getitem__.return_value = {"pc_lights_off_at_shutdown": True, "room_lights_off_at_shutdown": True}
        a.manager = SimpleNamespace(lights_off_now=lambda pc, room: off.append(time.monotonic()))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(app_module, "APP_DIR", Path(tmp.name)):
            t0 = time.monotonic()
            a._on_windows_shutdown()
        self.assertLess(off[0] - t0, 0.5)                        # (not after the bye's 1.5 s)
        self.assertEqual([k for k, _ in svc.calls], ["bye"])      # (and the bye still went, within the time there was)

    def test_a_trace_that_cant_be_written_doesnt_skip_the_lights(self):
        Service().install(self)
        a = fresh_app()
        off = []
        a.config = mock.MagicMock()
        a.config.__getitem__.return_value = {}
        a.manager = SimpleNamespace(lights_off_now=lambda pc, room: off.append(1))
        with mock.patch.object(app_module, "APP_DIR", Path("Z:/no/such/folder/at/all")):
            a._on_windows_shutdown()
        self.assertEqual(off, [1])
        a.config.save_now.assert_called_once()


if __name__ == "__main__":
    unittest.main()
