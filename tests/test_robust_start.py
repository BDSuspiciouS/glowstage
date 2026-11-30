"""Starting up and coming back from damage: a busy port or a missing game folder, a settings file of
the wrong shape or one a virus scanner holds, a wake-up the PC slept through, hand-edited night limits,
half-written game files, a racing listener that restarts, and lights locked during a temporary look."""

import datetime
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from glowstage import backups, games, night, racing, rocket_league
from glowstage.config import PRESETS_VERSION, Config
from glowstage.devices.base import Device
from glowstage.focus import BREAK_COLOR
from glowstage.manager import DeviceManager
from glowstage.racing import RacingListener
from glowstage.rocket_league import RocketLeagueState
from tests.test_dota import steam
from tests.test_rocket_league import update
from tests.test_wake import Base as WakeBase, at as wake_at


# ---- 1. games: a busy port and a missing game folder must not stop the start -------------------

class GamesStart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(games, "steam_libraries", return_value=[]),
                        mock.patch.object(games, "find_rocket_league", return_value=None)]
        for p in self.patches:
            p.start()
        self.busy = socket.socket()
        self.busy.bind(("127.0.0.1", 0))
        self.busy.listen(1)
        self.g = games.Games(Config(Path(self.tmp.name) / "config.json"), lambda: None)

    def tearDown(self):
        self.g.stop()
        self.busy.close()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def stops_soon(self):
        t = threading.Thread(target=self.g._unlisten, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "_unlisten hangs: the listener was never served")

    def test_a_busy_port_and_a_missing_cs2_folder_still_start_and_stop(self):
        self.g.settings.update(cs2=True, port=self.busy.getsockname()[1], token="tok")
        self.g.start()                                  # (must not raise)
        self.assertIsNotNone(self.g._server)
        self.assertNotEqual(self.g.settings["port"], self.busy.getsockname()[1])
        self.stops_soon()

    def test_a_cs2_file_that_can_not_be_written_is_only_logged(self):
        lib = steam(self.tmp.name, dota=False, cs2=True)
        with mock.patch.object(games, "steam_libraries", return_value=[lib]):
            cfg = lib / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "csgo" / "cfg" / games.CFG_NAME
            cfg.mkdir()                                 # (a folder where the file should go: the write fails)
            self.g.settings.update(cs2=True, port=self.busy.getsockname()[1], token="tok")
            self.g.start()
            self.assertIsNotNone(self.g._server)
            self.stops_soon()
            self.assertEqual(list(cfg.parent.glob("*.glowstage-tmp")), [])

    def test_a_damaged_port_setting_is_just_no_saved_port(self):
        for bad in ("abc", None, [], {}, "99999", -5, 1e400):
            with self.subTest(port=bad):
                g = games.Games(self.g.config, lambda: None)
                g.settings.update(cs2=True, port=bad, token="tok")
                g.start()
                self.assertIsNotNone(g._server)
                self.assertIsInstance(g.settings["port"], int)
                g.stop()

    def test_the_cfg_files_are_written_whole(self):
        lib = steam(self.tmp.name, dota=True, cs2=True)
        with mock.patch.object(games, "steam_libraries", return_value=[lib]):
            self.g.settings.update(port=51234, token="tok")
            path = self.g._write_cfg()
            self.assertIn("51234", path.read_text(encoding="utf-8"))
            with mock.patch.object(rocket_league.os, "replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    self.g._write_cfg("dota")
            self.assertEqual(list(path.parent.glob("*.glowstage-tmp")), [])
            self.assertIn("51234", self.g._write_cfg("dota").read_text(encoding="utf-8"))

    def test_odd_json_gets_an_answer_and_odd_fields_are_ignored(self):
        self.g.settings.update(cs2=True, port=0, token="tok")
        self.g.start()
        port = self.g._server.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for body in (b"[]", b"5", b'"text"', b"null"):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=body, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as e:
                opener.open(req, timeout=3)
            self.assertEqual(e.exception.code, 400, body)
        odd = {"auth": {"token": "tok"}, "provider": [], "map": "x", "player": {"state": {"health": "lots", "round_kills": [1]}},
               "round": {"phase": ["a"], "bomb": {"x": 1}}}
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=json.dumps(odd).encode(), method="POST")
        self.assertEqual(opener.open(req, timeout=3).status, 200)
        s = games.CS2State()
        s.feed({"player": {"state": {"health": "x", "armor": None, "round_kills": "y", "flashed": {}}}, "round": []}, 1.0)
        s.feed([], 2.0)
        self.assertEqual((s.health, s.armor), (100, 0))


class ManagerStart(unittest.TestCase):
    def test_one_part_failing_does_not_stop_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = DeviceManager(Config(Path(tmp) / "config.json"))
            parts = ("openrgb", "razer", "steelseries", "discovery", "engine", "games", "obs", "mqtt", "automations",
                     "night", "presence", "attention", "soundalerts", "newyear")
            started = []
            patches = [mock.patch.object(getattr(m, p), "start", side_effect=lambda p=p: started.append(p)) for p in parts]
            patches += [mock.patch.object(m, name) for name in ("_monitor", "_scheduler", "_discover_direct")]
            for p in patches:
                p.start()
            try:
                getattr(m, "games").start.side_effect = RuntimeError("boom")
                m.start()
            finally:
                for p in patches:
                    p.stop()
                m._stop.set()
            self.assertEqual(started, [p for p in parts if p != "games"])


# ---- 2 and 3. config.json of the wrong shape, or one that can't be opened --------------------------

GOOD = {"presets": [{"name": "Mine"}], "settings": {"setup_done": True, "presets_version": PRESETS_VERSION}, "states": {}}


class ConfigShapes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        (self.path.parent / "backups").mkdir()
        (self.path.parent / "backups" / "config-2026-01-01.json").write_text(json.dumps(GOOD), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def broken(self):
        return sorted(self.path.parent.glob("config.broken*.json"))

    def test_wrong_shapes_are_damage_and_the_newest_good_copy_comes_back(self):
        shapes = [{"settings": []}, {"settings": {"presets_version": "5"}}, {"settings": {"presets_version": None}},
                  {"presets": {}}, {"presets": ["a string"]}, {"presets": [{"name": 5}]}, {"states": []}, {"settings": "x"}]
        for shape in shapes:
            with self.subTest(shape=shape):
                for f in self.broken():
                    f.unlink()
                self.path.write_text(json.dumps(shape), encoding="utf-8")
                c = Config(self.path)
                self.assertTrue(c.recovered)
                self.assertEqual([p["name"] for p in c.data["presets"]], ["Mine"])
                self.assertEqual(len(self.broken()), 1)

    def test_a_shape_that_only_fails_later_is_damage_too(self):
        self.path.write_text(json.dumps(GOOD), encoding="utf-8")
        real = Config._build
        calls = []

        def build(self_, data):
            calls.append(1)
            if len(calls) == 1:
                raise KeyError("odd")
            return real(self_, data)

        with mock.patch.object(Config, "_build", build):
            c = Config(self.path)
        self.assertTrue(c.recovered)
        self.assertEqual(len(self.broken()), 1)

    def test_backups_do_not_restore_such_a_file(self):
        for shape in ({"presets": [], "settings": []}, {"presets": [], "settings": {"presets_version": "5"}},
                      {"presets": [], "settings": {"presets_version": None}}, {"presets": {}},
                      {"presets": ["x"]}, {"presets": [{"name": 1}]}, {"presets": [], "states": []}, {"settings": {}}):
            with self.subTest(shape=shape):
                self.assertFalse(backups.valid(shape))
        self.assertTrue(backups.valid({"presets": [], "settings": {"presets_version": 3}, "states": {}}))
        self.assertTrue(backups.valid({"presets": [{"name": "a"}]}))
        self.assertFalse(backups.valid({"settings": {"presets_version": True}, "presets": []}))
        self.assertTrue(backups.valid({}, loose=True))
        self.assertFalse(backups.valid({"settings": []}, loose=True))

    def test_a_file_that_cannot_be_opened_is_retried_and_never_moved(self):
        self.path.write_text(json.dumps({**GOOD, "settings": {**GOOD["settings"], "marker": 7}}), encoding="utf-8")
        real = Path.read_text
        fails = [3]

        def flaky(p, *a, **k):
            if p == self.path and fails[0] > 0:
                fails[0] -= 1
                raise PermissionError("sharing violation")
            return real(p, *a, **k)

        with mock.patch("glowstage.config.READ_WAIT", 0), mock.patch.object(Path, "read_text", flaky):
            c = Config(self.path)                       # (the fourth try works)
            self.assertEqual(c.data["settings"]["marker"], 7)
            fails[0] = 99
            with self.assertRaises(OSError) as e:
                Config(self.path)
            self.assertIn("was left as it is", str(e.exception))
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.broken(), [])
        self.assertEqual(json.loads(real(self.path, encoding="utf-8"))["settings"]["marker"], 7)

    def test_every_broken_file_keeps_its_own_name(self):
        with mock.patch("glowstage.config.time.strftime", return_value="20260101-000000"):
            for _ in range(3):
                self.path.write_text("{ not json", encoding="utf-8")
                Config(self.path)
        self.assertEqual(len(self.broken()), 3)

    def test_a_file_that_cannot_be_moved_does_not_stop_the_start(self):
        self.path.write_text("{ not json", encoding="utf-8")
        real = Path.replace

        def replace(p, target):
            if p == self.path:
                raise PermissionError("held")
            return real(p, target)

        with mock.patch.object(Path, "replace", replace):
            c = Config(self.path)
        self.assertTrue(c.recovered)


# ---- 4. wake-up: a PC that slept through it, and one just after midnight ---------------------------

class WakeLate(WakeBase):
    def test_slept_through_puts_the_lights_back(self):
        before = {i: st.to_dict() for i, st in self.m.states.items()}
        self.w.start(30)
        t0 = self.w.started
        self.assertFalse(self.w.tick(t0 + 30 * 60 + 3 * 3600))
        self.assertFalse(self.w.active)
        self.assertEqual({i: st.to_dict() for i, st in self.m.states.items()}, before)

    def test_a_little_late_still_finishes(self):
        self.w.start(30)
        t0 = self.w.started
        self.assertFalse(self.w.tick(t0 + 30 * 60 + 100))
        self.assertEqual(self.st("lamp").brightness, 100)


class WakeAfterMidnight(WakeBase):
    def setUp(self):
        super().setUp()
        self.m.sun_times = lambda day: ("05:30", "21:00")
        self.fired = {}

    def due(self, now):
        return [s["action"] for s in self.m.due_schedules(now, self.fired)]

    def test_a_wake_up_just_after_midnight_starts_the_evening_before_with_its_full_length(self):
        self.m.set_schedules([{"time": "00:10", "action": "wake:30"}])
        self.assertEqual(self.due(wake_at(0, 0, 10)), [])               # (not at 00:00 with 20 minutes left)
        evening = datetime.datetime(2026, 6, 9, 23, 40, 5)
        self.assertEqual(self.due(evening - datetime.timedelta(seconds=10)), [])
        self.assertEqual(self.due(evening), ["wake:30"])
        self.assertEqual(self.due(evening + datetime.timedelta(seconds=20)), [])    # once

    def test_it_follows_the_day_the_wake_up_is_on(self):
        self.m.set_schedules([{"time": "00:10", "days": [2], "action": "wake:30"}])    # Wednesday
        self.assertEqual(self.due(datetime.datetime(2026, 6, 10, 23, 40, 5)), [])     # (that's for Thursday)
        self.assertEqual(self.due(datetime.datetime(2026, 6, 9, 23, 40, 5)), ["wake:30"])

    def test_one_that_fits_in_the_day_still_starts_in_the_day(self):
        self.m.set_schedules([{"time": "00:30", "action": "wake:30"}])
        self.assertEqual(self.due(wake_at(0, 0, 5)), ["wake:30"])

    def test_sunrise_clamped_to_midnight_also_starts_the_evening_before(self):
        self.m.sun_times = lambda day: ("00:05", "21:00")
        self.m.set_schedules([{"time": "sunrise", "offset": 0, "action": "wake:15"}])
        self.assertEqual(self.due(datetime.datetime(2026, 6, 9, 23, 50, 5)), ["wake:15"])


# ---- 5. night limit with a hand-edited file ---------------------------------------------------------

class NightDamaged(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_odd_values_fall_back_to_the_defaults(self):
        settings = self.m.config["settings"]
        noon = datetime.datetime(2026, 6, 10, 23, 30).timestamp()
        for bad in ({"on": True, "from": 23, "to": "7", "max": "30"}, {"on": True, "from": "23:00", "to": None, "max": [5]},
                    {"on": "yes", "from": {}, "to": 7.5, "max": True}, {"on": True, "from": "07:00", "to": "07:00", "max": 0},
                    {"on": True, "max": 1e9}, "text", 5, None):
            for skip in ("tomorrow", [], float("inf"), None, {"a": 1}):
                with self.subTest(limit=bad, skip=skip):
                    settings["night_limit"], settings["night_skip_until"] = bad, skip
                    top = self.m.night.ceiling(noon)
                    self.assertIn(top, (None, night.DEFAULT["max"]))
                    info = self.m.night.describe(noon)
                    self.assertEqual((info["from"], info["to"]), (night.DEFAULT["from"], night.DEFAULT["to"]))
                    self.assertIsInstance(info["max"], int)
        settings["night_limit"], settings["night_skip_until"] = {"on": True, "from": "23:00", "to": "07:00", "max": 30}, 0
        self.assertEqual(self.m.night.ceiling(noon), 30)
        settings["night_skip_until"] = noon + 100
        self.assertIsNone(self.m.night.ceiling(noon))


# ---- 6. Rocket League's ini and the cfg files ---------------------------------------------------------

class RocketLeagueIni(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "DefaultStatsAPI.ini"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_failed_write_leaves_the_file_as_it_was(self):
        text = "[TAGame.MatchStatsExporter_TA]\r\nPacketSendRate=0\r\nPort=49123\r\n"
        self.path.write_bytes(text.encode())
        with mock.patch.object(rocket_league.os, "replace", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                rocket_league.write_stats_api(self.path, {"PacketSendRate": 30})
        self.assertEqual(self.path.read_bytes(), text.encode())
        self.assertEqual(list(self.path.parent.glob("*.glowstage-tmp")), [])

    def test_every_line_of_a_key_is_updated_so_the_last_one_agrees(self):
        self.path.write_bytes(b"[TAGame.MatchStatsExporter_TA]\nPacketSendRate=5\nPort=49123\nPacketSendRate=7\n")
        rocket_league.write_stats_api(self.path, {"PacketSendRate": 30})
        self.assertEqual(rocket_league.read_stats_api(self.path)["PacketSendRate"], "30")
        self.assertEqual(self.path.read_bytes().count(b"PacketSendRate=30"), 2)
        rocket_league.switch_off(self.path, {"PacketSendRate": "0"})
        self.assertEqual(rocket_league.read_stats_api(self.path)["PacketSendRate"], "0")

    def test_without_a_note_of_the_original_the_line_stays(self):
        self.path.write_bytes(b"[TAGame.MatchStatsExporter_TA]\nPacketSendRate=30\n")
        rocket_league.switch_off(self.path, None)
        self.assertEqual(rocket_league.read_stats_api(self.path)["PacketSendRate"], "30")
        rocket_league.switch_off(self.path, {"PacketSendRate": None, "Port": None})
        self.assertEqual(rocket_league.read_stats_api(self.path)["PacketSendRate"], "0")

    def test_a_score_that_is_not_a_number_is_no_score(self):
        for bad in ("nan", "inf", float("nan"), "-inf", "x", None):
            with self.subTest(score=bad):
                s = RocketLeagueState()
                s.feed("UpdateState", update(score=(bad, 2)), 1.0)
                self.assertEqual(s.score, [0, 2])


# ---- 7. racing: starting again must not leave a deaf listener -------------------------------------------

class HeldPorts:
    """Stands in for the bound UDP ports: a port is held until its socket is closed, and a read waits a while."""

    def __init__(self):
        self.held = set()
        self.lock = threading.Lock()
        self.bind_failures = 0

    def make(self, port):
        with self.lock:
            if port in self.held:
                self.bind_failures += 1
                raise OSError(10048, "address in use")
            self.held.add(port)
        ports = self

        class Sock:
            def settimeout(self, t):
                pass

            def recvfrom(self, n):
                time.sleep(0.4)
                raise TimeoutError

            def close(self):
                with ports.lock:
                    ports.held.discard(port)
        return Sock()


class RacingRestart(unittest.TestCase):
    def test_a_second_start_waits_for_the_old_threads_to_let_go_of_the_ports(self):
        ports = HeldPorts()
        lis = RacingListener(make_socket=ports.make, sim_opener=lambda *a: None, gt7_socket=lambda p: None)
        try:
            lis.start(5301, 20778)
            deadline = time.time() + 3
            while len(ports.held) < 3 and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(ports.held), 3)
            lis.start(5301, 20778)
            deadline = time.time() + 3
            while len(ports.held) < 3 and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(ports.held), 3)
            self.assertEqual(ports.bind_failures, 0)
            self.assertEqual(lis.problem(), "")
        finally:
            threads = list(lis._threads)
            lis.stop()
            for t in threads:
                t.join(3)


# ---- 8. a light locked during a temporary look comes back with the rest ------------------------------------

class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class LockedDuringALook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        for i, group in (("lamp", "room"), ("strip", "room"), ("case", "pc")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 40})
        alive = type("Alive", (), {"is_alive": lambda self: True})()   # steps by hand here
        for t in (self.m.focus, self.m.breathe, self.m.newyear, self.m.cycle, self.m.sleep, self.m.wake):
            t._thread = alive
        self.before = {i: st.to_dict() for i, st in self.m.states.items()}

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def back(self):
        return {i: st.to_dict() for i, st in self.m.states.items()}

    def test_restore_looks_skips_a_locked_light_unless_it_is_the_callers(self):
        self.m.update(None, {"color": "#ff0000"})
        self.m.set_locked("lamp", True)
        self.m.restore_looks(self.before, "", own=("strip",))
        self.assertEqual(self.m.states["strip"].color, "#123456")
        self.assertEqual(self.m.states["lamp"].color, "#ff0000")
        self.m.restore_looks(self.before, "", own=("lamp",))
        self.assertEqual(self.m.states["lamp"].color, "#123456")

    def test_a_focus_break_gives_back_a_light_locked_meanwhile(self):
        f = self.m.focus
        f.start(25, 5, 3, "", now=1000.0)
        self.assertTrue(f.tick(1000.0 + 25 * 60))
        self.assertEqual(f.phase, "break")
        self.assertEqual(self.m.states["lamp"].color, BREAK_COLOR)
        self.m.set_locked("lamp", True)
        self.assertTrue(f.tick(1000.0 + 30 * 60))
        self.assertEqual(f.phase, "work")
        self.assertEqual(self.back(), self.before)

    def test_a_breathing_exercise_gives_back_a_light_locked_meanwhile(self):
        b = self.m.breathe
        b.start(now=5000.0)
        self.m.set_locked("lamp", True)
        b.cancel()
        self.assertEqual(self.back(), self.before)

    def test_the_new_year_countdown_gives_back_a_light_locked_meanwhile(self):
        ny = self.m.newyear
        now = datetime.datetime(2026, 12, 31, 23, 59, 50)
        self.assertTrue(ny._begin(now, now + datetime.timedelta(seconds=10), 30, trial=True))
        self.assertEqual(self.m.states["lamp"].mode, "effect")
        self.m.set_locked("lamp", True)
        ny.cancel()
        self.assertEqual(self.back(), self.before)


if __name__ == "__main__":
    unittest.main()
