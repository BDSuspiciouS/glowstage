"""A review of the lights core after "Glowstage froze": the locks, closing, the monitor thread, saving the settings, the
effects engine and the shutdown. Nothing real is touched: a temp settings file, fake lights, no OpenRGB, Razer, SteelSeries,
discovery or network; the threads are stand-ins stopped by hand."""

import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import manager as manager_module
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.engine import EffectEngine
from glowstage.idledim import IdleDim
from glowstage.manager import DeviceManager, DeviceWorker
from glowstage.state import LightState


class FakeLight(Device):
    def __init__(self, dev_id, group="pc"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True
        self.shown = []

    def show_color(self, rgb, state):
        self.shown.append(state.brightness)

    def power_off(self):
        self.shown.append(0)


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)

    def tearDown(self):
        self.m._stop.set()
        if self.config._timer:
            self.config._timer.cancel()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()


class LockOrder(Rig):
    """Dim when idle and the manager never take their locks in opposite orders (the dim shares the manager's own lock)."""

    def test_the_dim_uses_the_managers_own_lock(self):
        self.assertIs(IdleDim(self.m)._lock, self.m.lock)

    def test_both_orders_from_two_threads_never_hang(self):
        for i in ("a", "b"):
            self.m._register(FakeLight(i))
        self.m.update(None, {"on": True, "mode": "color", "color": "#ffffff", "brightness": 100})
        t = [1000.0]
        d = self.m.idledim = IdleDim(self.m, clock=lambda: t[0], idle=lambda: 99999.0, call_check=lambda: False, screen=lambda: None)
        self.config["settings"].update({"idle_dim": 5, "idle_dim_lights": "pc", "idle_dim_level": 20})
        errors = []

        def phone():            # manager lock first, then the dim (_apply -> touched; _register -> cap_for)
            try:
                for k in range(150):
                    self.m.update(None, {"brightness": 50 + k % 40})
                    with self.m.lock:
                        self.m.cap_for("a")
            except Exception as e:
                errors.append(e)

        def looker():           # the dim first, then the manager (_start/_watch -> targets, touches, note)
            try:
                for k in range(150):
                    t[0] += 3.0
                    d._armed = True
                    d.tick()
                    d.wake()
            except Exception as e:
                errors.append(e)
        threads = [threading.Thread(target=phone, daemon=True), threading.Thread(target=looker, daemon=True)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(20)
        self.assertFalse(any(th.is_alive() for th in threads), "a lock-order deadlock: the threads are stuck")
        self.assertEqual(errors, [])


class Closing(Rig):
    def stubs(self):
        names = ("locks", "micmute", "busy", "nanotouch", "netwatch", "rainwatch", "airwatch", "volume", "timerkeys",
                 "hotkeyglow", "gamekeys", "attention", "soundalerts", "automations", "sleep", "wake", "glide", "cycle",
                 "focus", "countdown", "breathe", "newyear", "wallpaper", "night", "idledim", "battery", "oktowake",
                 "presence", "reminders", "games", "obs", "mqtt", "engine", "discovery", "openrgb", "razer", "steelseries")
        return {n: mock.patch.object(getattr(self.m, n), "stop") for n in names}

    def test_one_part_failing_does_not_skip_the_rest_or_the_save(self):
        started = {n: p.start() for n, p in self.stubs().items()}
        self.addCleanup(mock.patch.stopall)
        started["busy"].side_effect = RuntimeError("boom")
        started["mqtt"].side_effect = OSError("gone")
        with mock.patch.object(self.config, "save_now") as save, self.assertLogs("glowstage.manager", "ERROR"):
            self.m.stop()
        started["razer"].assert_called_once()
        started["steelseries"].assert_called_once()
        self.assertGreaterEqual(save.call_count, 1)

    def test_the_settings_are_saved_before_the_parts_stop(self):
        order = []
        started = {n: p.start() for n, p in self.stubs().items()}
        self.addCleanup(mock.patch.stopall)
        started["locks"].side_effect = lambda: order.append("locks")
        with mock.patch.object(self.config, "save_now", side_effect=lambda: order.append("save")):
            self.m.stop()
        self.assertEqual(order[0], "save")
        self.assertLess(order.index("save"), order.index("locks"))

    def test_a_save_that_hangs_does_not_hang_closing(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(self.config, "save_now", side_effect=lambda: release.wait(30)):
            began = time.monotonic()
            with self.assertLogs("glowstage.manager", "WARNING"):
                self.m._save_bounded(0.2)
            self.assertLess(time.monotonic() - began, 3.0)


class Monitor(Rig):
    def test_an_error_in_one_look_keeps_the_thread_alive(self):
        looks = []

        def look():
            looks.append(1)
            raise RuntimeError("a look failed")
        waits = iter([False, False, False, True])
        fake_stop = mock.Mock()
        fake_stop.wait.side_effect = lambda timeout=None: next(waits)
        self.m._stop = fake_stop
        with mock.patch.object(self.m.drops, "look", look), self.assertLogs("glowstage.manager", "ERROR") as logs:
            self.m._monitor()
        self.assertEqual(len(looks), 3)                # (it kept looking after the first failure)
        self.assertEqual(len(logs.records), 1)         # (the same error is not logged every time)


class Saving(Rig):
    def test_a_text_that_cannot_be_made_is_tried_again(self):
        for err in (RuntimeError("changed size"), TypeError("not serializable")):
            with mock.patch.object(self.config, "text", side_effect=err):
                with self.assertLogs("glowstage.config", "WARNING"):
                    self.config.save_now()             # (no exception)
            self.assertIsNotNone(self.config._timer)
            self.config._timer.cancel()
            self.config._timer = None

    def test_the_wait_grows_but_is_bounded(self):
        waits = []
        real = threading.Timer

        def timer(wait, fn):
            waits.append(wait)
            return real(3600, fn)
        with mock.patch.object(self.config, "text", side_effect=TypeError("x")), mock.patch("glowstage.config.threading.Timer", timer):
            with self.assertLogs("glowstage.config", "WARNING"):
                for _ in range(8):
                    self.config.save_now()
        self.assertEqual(waits[0], 5.0)
        self.assertLessEqual(max(waits), 60.0)
        self.assertGreater(waits[2], waits[0])
        if self.config._timer:
            self.config._timer.cancel()


class Engine(Rig):
    def test_a_frame_error_is_logged_once_not_every_frame(self):
        eng = self.m.engine
        calls = []

        def frame(now):
            calls.append(1)
            if len(calls) >= 40:
                eng._stop.set()
            raise ValueError("bad frame")
        with mock.patch.object(eng, "_frame", frame), mock.patch.object(manager_module.time, "sleep", lambda s: None), \
                mock.patch("glowstage.engine.time.sleep", lambda s: None), self.assertLogs("glowstage.engine", "ERROR") as logs:
            eng._run()
        self.assertEqual(len(calls), 40)
        self.assertEqual(len(logs.records), 1)

    def test_a_different_error_is_logged_again(self):
        eng = self.m.engine
        with self.assertLogs("glowstage.engine", "ERROR") as logs:
            for exc in (ValueError("a"), ValueError("a"), KeyError("b")):
                try:
                    raise exc
                except Exception as e:
                    eng._log_frame_error(e)
        self.assertEqual(len(logs.records), 2)

    def test_restart_waits_for_the_old_thread_so_only_one_runs(self):
        eng = EffectEngine(self.m)
        ticks = {"running": 0, "max": 0}
        lock = threading.Lock()

        def frame(now):
            with lock:
                ticks["running"] += 1
                ticks["max"] = max(ticks["max"], ticks["running"])
            time.sleep(0.3)             # (a slow frame: the old thread is still in it when restart is called)
            with lock:
                ticks["running"] -= 1
            return False
        eng._frame = frame
        eng.start()
        old = eng._thread
        time.sleep(0.1)
        eng.stop()
        eng.restart()
        time.sleep(0.8)
        eng.stop()
        eng._thread.join(3)
        self.assertFalse(old.is_alive())
        self.assertEqual(ticks["max"], 1)

    def test_a_stopped_old_thread_keeps_its_own_stop_event(self):
        eng = EffectEngine(self.m)
        eng._frame = lambda now: False
        eng.start()
        first, old = eng._stop, eng._thread
        eng.stop()
        eng.restart()
        self.assertIsNot(eng._stop, first)
        self.assertTrue(first.is_set())
        self.assertFalse(eng._stop.is_set())
        self.assertFalse(old.is_alive())
        eng.stop()
        eng._thread.join(3)


class Shutdown(Rig):
    def test_nothing_reaches_a_light_while_windows_shuts_down(self):
        light = FakeLight("fan")
        self.m._register(light)
        self.m.update(None, {"on": True, "mode": "color", "color": "#ffffff", "brightness": 100})
        self.settle()
        light.shown.clear()
        self.m.lights_off_now(pc=True, room=False)
        light.shown.clear()
        self.m.update(None, {"brightness": 70})        # (a schedule, the phone, a glide in those seconds)
        self.m.workers["fan"].submit(LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000", "brightness": 90}), instant=True)
        self.settle()
        time.sleep(0.2)
        self.assertEqual(light.shown, [])

    def test_the_lights_come_back_when_the_shutdown_is_called_off(self):
        light = FakeLight("fan")
        self.m._register(light)
        self.m.update(None, {"on": True, "mode": "color", "color": "#ffffff", "brightness": 100})
        self.settle()
        self.m.lights_off_now(pc=True, room=False)
        self.m.update(None, {"brightness": 70})
        light.shown.clear()
        self.m.resume_after_shutdown_called_off()
        self.settle()
        self.m.engine.stop()
        self.assertIn(70, light.shown)                 # (the change made meanwhile is what comes back)

    def test_a_worker_without_a_hold_sends_as_before(self):
        light = FakeLight("x")
        w = DeviceWorker(light, lambda d, e: None)
        w.submit(LightState.from_dict({"on": True, "mode": "color", "color": "#ffffff", "brightness": 40}))
        for _ in range(300):
            if light.shown:
                break
            time.sleep(0.01)
        w.stop()
        self.assertEqual(light.shown, [40])

    def settle(self):
        for w in list(self.m.workers.values()):
            for _ in range(300):
                if not w.busy:
                    break
                time.sleep(0.01)


class DirectDiscovery(Rig):
    def test_a_keyboard_that_was_not_ready_is_found_on_a_later_look(self):
        kb = FakeLight("qmk:1")
        kb.kind = "qmk"
        answers = iter([[], [kb]])
        waits = []

        def wait(timeout=None):
            waits.append(timeout)
            return False
        self.m._stop = mock.Mock(wait=wait)
        with mock.patch.object(manager_module.asrock_gpu, "discover", return_value=[]), \
                mock.patch.object(manager_module.qmk_keyboard, "discover", side_effect=lambda: next(answers, [])), \
                mock.patch.object(self.m, "_came_online"):
            self.m._discover_direct()
        self.assertIn("qmk:1", self.m.devices)
        self.assertEqual(sum(waits), 600.0)            # (30 s, 2 min and 10 min after the start)
        self.assertEqual(len(waits), 3)

    def test_a_kind_that_was_found_is_not_opened_again(self):
        kb = FakeLight("qmk:1")
        kb.kind = "qmk"
        opened = []
        self.m._stop = mock.Mock(wait=lambda timeout=None: False)

        def discover():
            opened.append(1)
            return [kb]
        with mock.patch.object(manager_module.asrock_gpu, "discover", return_value=[]), \
                mock.patch.object(manager_module.qmk_keyboard, "discover", discover), mock.patch.object(self.m, "_came_online"):
            self.m._discover_direct()
        self.assertEqual(len(opened), 1)

    def test_closing_ends_the_looking(self):
        self.m._stop = mock.Mock(wait=lambda timeout=None: True)
        with mock.patch.object(manager_module.asrock_gpu, "discover", return_value=[]) as a, \
                mock.patch.object(manager_module.qmk_keyboard, "discover", return_value=[]):
            self.m._discover_direct()
        self.assertEqual(a.call_count, 1)


if __name__ == "__main__":
    unittest.main()
