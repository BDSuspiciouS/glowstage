"""Check my setup (Setup → App): each check with fakes, the time limit, the text to copy and the api calls.
Nothing here asks Windows anything: the network, the sound and the displays come in as fakes."""

import json
import os
import re
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import backups, setup_check
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.paths import VERSION
from glowstage.screen import Monitor
from glowstage.setup_check import BAD, OK, UNKNOWN, WARN, Probes, Result, Run

NOW = time.time()
UI = Path(__file__).parent.parent / "glowstage" / "ui"


class Light(Device):
    def __init__(self, dev_id, kind="wled", online=True, error=None, paired=None):
        super().__init__(dev_id, dev_id)
        self.kind, self.online, self.error, self.pixel_count = kind, online, error, 30
        self._paired = paired

    def apply(self, state):
        pass

    def extra_info(self):
        return {} if self._paired is None else {"paired": self._paired}


class FakeAudio:
    def __init__(self, source="", device="", missing=False, active=False):
        self.source, self.device, self.missing, self.active = source, device, missing, active

    def probe(self):
        raise AssertionError("the real sound is never opened in a test")


class FakeGames:
    def __init__(self, **on):
        self.settings = dict(on)
        self.info = {k: {"found": True, "fileThere": True, "receiving": False, "inMatch": False}
                     for k in ("cs2", "dota", "rl")}
        self.info["lol"] = {"inMatch": False}
        self.info["racing"] = {"problem": "", "forzaPort": 5300, "f1Port": 20777, "outgaugePort": 4444, "seen": ""}
        self.racing = False
        self.calls = []

    def describe(self):
        return self.info

    def racing_on(self):
        return self.racing

    def connect(self):
        self.calls.append("cs2")

    def connect_dota(self):
        self.calls.append("dota")

    def connect_rl(self):
        self.calls.append("rl")


def openrgb(status="connected", path="C:/OpenRGB/OpenRGB.exe", message="", elevated=False, pawnio=True):
    return SimpleNamespace(describe=lambda: {"status": status, "path": path, "message": message, "elevated": elevated, "pawnio": pawnio},
                           restarts=[], restart=lambda *a: None)


class FakeApp:
    """Everything a healthy Glowstage has, by default; a test spoils one thing."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.config = Config(self.folder / "config.json")
        self.config.save_now()
        self.manager = SimpleNamespace(
            devices={}, openrgb=openrgb(), games=FakeGames(),
            obs=SimpleNamespace(describe=lambda: {"on": False, "status": "", "text": ""}),
            discovery=SimpleNamespace(last_scan=NOW - 20, scanning=0),
            engine=SimpleNamespace(audio=FakeAudio()),
            searched=[], search=lambda: None)
        self.remote = SimpleNamespace(settings={"on": False}, describe=lambda: {"on": False, "url": "", "error": ""})
        self.online = SimpleNamespace(cache={"checked": NOW - 3600, "latest": None}, update=lambda: None, checks=[],
                                      check_now=lambda: None)
        self.add(Light("Desk strip"), Light("Shelf"), Light("hue:lamp", kind="lifx"))
        copies = backups.folder_for(self.config.path)         # (a copy from yesterday, as a week of use leaves)
        copies.mkdir()
        (copies / "config-2026-11-28.json").write_text("{}", encoding="utf-8")
        yesterday = NOW - 86400
        os.utime(copies / "config-2026-11-28.json", (yesterday, yesterday))

    def add(self, *lights):
        for d in lights:
            self.manager.devices[d.id] = d

    def remote_on(self, url="http://192.168.1.23:49733/?k=SECRET-PHONE-KEY", error=""):
        self.remote.settings["on"] = True
        self.remote.describe = lambda: {"on": True, "url": url, "error": error}


def probes(**over):
    base = dict(lan_ip=lambda: "192.168.1.23", network_category=lambda ip: "Private",
                monitors=lambda: [Monitor("\\\\.\\DISPLAY1", (0, 0, 2560, 1440), True)],
                audio=lambda: {"device": "Speakers", "kind": "local", "peak": 0.2}, now=lambda: NOW)
    base.update(over)
    return Probes(**base)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = FakeApp(self.tmp.name)

    def tearDown(self):
        self.app.config.closed = True
        self.tmp.cleanup()

    def run_check(self, fn, **over):
        return fn(self.app, probes(**over))


class Healthy(Base):
    def test_all_good_is_all_green(self):
        self.app.manager.openrgb = openrgb(status="offline", path="")      # (not installed: fine too)
        run = Run(self.app, probes()).start()
        self.assertTrue(run.wait(5))
        rows = run.results()
        self.assertEqual([r.id for r in rows], ["lights", "openrgb", "network", "sound", "screen", "updates", "backups", "settings"])
        self.assertEqual({r.level for r in rows}, {OK}, [(r.id, r.text) for r in rows if r.level != OK])
        state = run.state()
        self.assertFalse(state["running"])
        self.assertEqual(state["counts"], {"ok": 8, "warn": 0, "bad": 0, "unknown": 0})
        self.assertIn("setup check", state["text"])

    def test_every_row_has_its_words_for_a_screen_reader(self):
        for level in (OK, WARN, BAD, UNKNOWN):
            self.assertTrue(Result("x", "X", level, "t").as_dict()["word"])


class Lights(Base):
    def test_all_answering(self):
        r = self.run_check(setup_check.check_lights)
        self.assertEqual((r.level, r.text), (OK, "3 lights found, all answering."))
        self.assertIsNone(r.action)

    def test_one_light_one_word(self):
        self.app.manager.devices = {}
        self.app.add(Light("Desk strip"))
        self.assertEqual(self.run_check(setup_check.check_lights).text, "1 light found, answering.")

    def test_one_not_answering_gets_its_own_tip(self):
        self.app.add(Light("Shelf", online=False, error="Not responding"))
        r = self.run_check(setup_check.check_lights)
        self.assertEqual((r.level, r.text), (WARN, "3 lights found, 2 answering."))
        self.assertEqual(r.details, ["Shelf: Not responding. " + setup_check.OFFLINE_TIPS["wled"]])
        self.assertEqual(r.action["do"], "search")

    def test_none_answering_is_a_problem(self):
        for d in self.app.manager.devices.values():
            d.online = False
        r = self.run_check(setup_check.check_lights)
        self.assertEqual((r.level, r.text), (BAD, "3 lights found, 0 answering."))
        self.assertEqual(len(r.details), 3)

    def test_a_light_waiting_to_be_paired_says_so(self):
        self.app.add(Light("Shapes", kind="nanoleaf", online=False, paired=False))
        r = self.run_check(setup_check.check_lights)
        self.assertEqual(r.level, WARN)
        self.assertIn("Shapes: it's waiting to be paired", r.details[0])

    def test_a_bridge_light_uses_the_bridge_tip(self):
        self.assertEqual(setup_check.offline_tip("hue"), setup_check.OFFLINE_TIPS["hue"])
        self.assertEqual(setup_check.offline_tip("dmx"), setup_check.OFFLINE_TIPS["hue"])      # (a hub)
        self.assertEqual(setup_check.offline_tip("lifx"), setup_check.DEFAULT_TIP)

    def test_hidden_lights_are_left_out(self):
        self.app.add(Light("Gone", online=False))
        self.app.config["hidden"].append("Gone")
        self.assertEqual(self.run_check(setup_check.check_lights).level, OK)

    def test_no_lights_offers_a_search(self):
        self.app.manager.devices = {}
        r = self.run_check(setup_check.check_lights)
        self.assertEqual((r.level, r.action["label"]), (WARN, "Find new lights"))

    def test_the_tips_are_the_ones_home_shows(self):
        """OFFLINE_TIPS in app.js and the ones here are one text."""
        js = (UI / "app.js").read_text(encoding="utf-8")
        body = re.search(r"const OFFLINE_TIPS = \{(.*?)\n\};", js, re.S).group(1)
        theirs = {k: json.loads(v) for k, v in re.findall(r'^\s*(\w+): ("(?:[^"\\]|\\.)*"),?\s*$', body, re.M)}
        self.assertEqual(theirs, setup_check.OFFLINE_TIPS)
        self.assertIn('"Check it has power and is on your network."', js)
        self.assertEqual(setup_check.DEFAULT_TIP, "Check it has power and is on your network.")


class OpenRGB(Base):
    def check(self, **kw):
        self.app.manager.openrgb = openrgb(**kw)
        return self.run_check(setup_check.check_openrgb)

    def test_running_with_devices(self):
        self.app.add(Light("RAM", kind="openrgb"), Light("Fan hub", kind="openrgb"))
        r = self.check()
        self.assertEqual((r.level, r.text), (OK, "OpenRGB is running and found 2 devices in your PC."))

    def test_not_running_offers_to_start_it(self):
        r = self.check(status="offline", message="Lost connection to OpenRGB, reconnecting...")
        self.assertEqual((r.level, r.action), (BAD, {"do": "start_openrgb", "label": "Start OpenRGB"}))

    def test_running_without_devices_says_administrator_and_pawnio(self):
        r = self.check()
        self.assertEqual(r.level, WARN)
        self.assertIn("administrator", r.tip)
        self.assertIn(setup_check.RAM_TIP_ADMIN, r.tip)
        self.assertEqual(r.action["do"], "admin_openrgb")
        r = self.check(pawnio=False)
        self.assertIn("PawnIO", r.tip)

    def test_already_as_administrator_offers_no_restart(self):
        self.assertIsNone(self.check(elevated=True).action)

    def test_not_installed_is_fine(self):
        r = self.check(status="offline", path="")
        self.assertEqual(r.level, OK)
        self.assertIsNone(r.action)

    def test_a_windows_prompt_waits(self):
        r = self.check(status="asking", message="Windows asks whether OpenRGB may start as administrator.")
        self.assertEqual((r.level, r.text, r.action), (WARN, "Windows asks whether OpenRGB may start as administrator.", None))

    def test_starting_and_an_error(self):
        self.assertEqual(self.check(status="launching").level, WARN)
        r = self.check(status="error", message="OpenRGB error: no server")
        self.assertEqual((r.level, r.text), (BAD, "OpenRGB error: no server"))


class Network(Base):
    def test_all_good(self):
        r = self.run_check(setup_check.check_network)
        self.assertEqual(r.level, OK)
        self.assertIn("192.168.1.23", r.text)
        self.assertIn("20 seconds ago", r.text)

    def test_no_network(self):
        r = self.run_check(setup_check.check_network, lan_ip=lambda: "")
        self.assertEqual((r.level, r.action["label"]), (BAD, "Find new lights"))
        self.assertIn("isn't on a network", r.text)

    def test_never_looked(self):
        self.app.manager.discovery.last_scan = 0.0
        self.assertEqual(self.run_check(setup_check.check_network).level, WARN)

    def test_a_search_long_ago(self):
        self.app.manager.discovery.last_scan = NOW - 3 * 3600
        r = self.run_check(setup_check.check_network)
        self.assertEqual(r.level, WARN)
        self.assertIn("3 hours ago", r.text)

    def test_looking_now(self):
        self.app.manager.discovery.scanning = 1
        self.assertIn("looking for lights right now", self.run_check(setup_check.check_network).text)

    def test_no_network_lights_found_offers_a_search(self):
        self.app.manager.devices = {}
        self.assertEqual(self.run_check(setup_check.check_network).action["do"], "search")


class PhoneRemote(Base):
    def test_off_has_no_row(self):
        self.assertIsNone(self.run_check(setup_check.check_remote))

    def test_private_network_is_fine_and_the_key_stays_out(self):
        self.app.remote_on()
        r = self.run_check(setup_check.check_remote)
        self.assertEqual(r.level, OK)
        self.assertIn("http://192.168.1.23:49733", r.text)
        self.assertNotIn("SECRET", json.dumps(r.as_dict()))

    def test_public_network_says_so_and_changes_nothing(self):
        self.app.remote_on()
        r = self.run_check(setup_check.check_remote, network_category=lambda ip: "Public")
        self.assertEqual(r.level, WARN)
        self.assertIn("set to Public", r.text)
        self.assertIn("Private", r.tip)
        self.assertIsNone(r.action)

    def test_the_address_asked_about_is_the_remote_s(self):
        self.app.remote_on()
        asked = []
        self.run_check(setup_check.check_remote, network_category=lambda ip: asked.append(ip) or "Private")
        self.assertEqual(asked, ["192.168.1.23"])

    def test_windows_not_saying(self):
        self.app.remote_on()
        r = self.run_check(setup_check.check_remote, network_category=lambda ip: "")
        self.assertEqual(r.level, OK)
        self.assertIn("couldn't read", r.text)

    def test_not_listening(self):
        self.app.remote_on(url="", error="This PC isn't on a network")
        r = self.run_check(setup_check.check_remote)
        self.assertEqual((r.level, r.text), (BAD, "This PC isn't on a network"))

    def test_the_category_lookup_only_takes_an_address(self):
        with mock.patch.object(setup_check.subprocess, "run", side_effect=AssertionError("no PowerShell for this")):
            self.assertEqual(setup_check.network_category("1.2.3.4'; Remove-Item x"), "")

    def test_the_category_lookup_reads_the_last_line(self):
        out = SimpleNamespace(stdout="WARNING: something\r\nPublic\r\n")
        with mock.patch.object(setup_check.subprocess, "run", return_value=out) as run:
            self.assertEqual(setup_check.network_category("192.168.1.23"), "Public")
        self.assertEqual(run.call_args.kwargs["timeout"], 4)
        with mock.patch.object(setup_check.subprocess, "run", side_effect=setup_check.subprocess.TimeoutExpired("powershell", 4)):
            self.assertEqual(setup_check.network_category("192.168.1.23"), "")


class Sound(Base):
    def test_listening_now_needs_no_probe(self):
        self.app.manager.engine.audio = FakeAudio(device="Headphones", active=True)
        r = self.run_check(setup_check.check_sound, audio=lambda: self.fail("the show is running: no probe"))
        self.assertEqual((r.level, r.text), (OK, "The light show is hearing Headphones right now."))

    def test_loopback_works(self):
        r = self.run_check(setup_check.check_sound)
        self.assertEqual((r.level, r.text), (OK, "Glowstage can hear what Speakers plays."))

    def test_nothing_playing_is_said(self):
        r = self.run_check(setup_check.check_sound, audio=lambda: {"device": "Speakers", "peak": 0.0})
        self.assertEqual(r.level, OK)
        self.assertIn("nothing was playing", r.text)
        self.assertIn("muted", r.tip)

    def test_no_sound_output(self):
        def fail():
            raise OSError("No speaker found")
        r = self.run_check(setup_check.check_sound, audio=fail)
        self.assertEqual(r.level, BAD)
        self.assertIn("No speaker found", r.text)
        self.assertIn("Sound", r.tip)

    def test_microphone_gone(self):
        self.app.manager.engine.audio = FakeAudio(source="default", missing=True)
        self.assertEqual(self.run_check(setup_check.check_sound).level, BAD)
        self.app.manager.engine.audio = FakeAudio(source="default", device="USB mic")
        self.assertIn("USB mic", self.run_check(setup_check.check_sound).text)


class Screen(Base):
    def test_displays_found(self):
        two = [Monitor("A", (0, 0, 2560, 1440), True), Monitor("B", (2560, 0, 4480, 1080), False)]
        r = self.run_check(setup_check.check_screen, monitors=lambda: two)
        self.assertEqual(r.level, OK)
        self.assertIn("2 displays found", r.text)
        self.assertIn("Main display", r.text)

    def test_none(self):
        self.assertEqual(self.run_check(setup_check.check_screen, monitors=lambda: []).level, BAD)


class Games(Base):
    def test_none_on_no_rows(self):
        self.assertIsNone(self.run_check(setup_check.check_games))

    def test_only_the_ones_switched_on(self):
        self.app.manager.games = FakeGames(cs2=True)
        rows = self.run_check(setup_check.check_games)
        self.assertEqual([r.id for r in rows], ["game_cs2"])
        self.assertEqual(rows[0].level, OK)

    def test_game_not_found(self):
        g = self.app.manager.games = FakeGames(cs2=True)
        g.info["cs2"]["found"] = False
        r = self.run_check(setup_check.check_games)[0]
        self.assertEqual(r.level, BAD)
        self.assertIsNone(r.action)

    def test_file_gone_can_be_put_back(self):
        g = self.app.manager.games = FakeGames(cs2=True, dota=True, rl=True)
        for k in ("cs2", "dota", "rl"):
            g.info[k]["fileThere"] = False
        rows = self.run_check(setup_check.check_games)
        self.assertEqual([(r.id, r.level, r.action["do"]) for r in rows],
                         [("game_cs2", BAD, "game_cs2"), ("game_dota", BAD, "game_dota"), ("game_rl", BAD, "game_rl")])

    def test_dota_reminds_about_its_launch_option(self):
        self.app.manager.games = FakeGames(dota=True)
        self.assertIn("-gamestateintegration", self.run_check(setup_check.check_games)[0].tip)

    def test_league_and_racing(self):
        g = self.app.manager.games = FakeGames(lol=True)
        g.racing = True
        g.info["racing"]["problem"] = "Port 5300 is busy"
        rows = {r.id: r for r in self.run_check(setup_check.check_games)}
        self.assertEqual(rows["game_lol"].level, OK)
        self.assertEqual((rows["game_racing"].level, rows["game_racing"].text), (BAD, "Port 5300 is busy."))
        g.info["racing"].update(problem="", seen="Forza")
        self.assertIn("Forza is sending", {r.id: r for r in self.run_check(setup_check.check_games)}["game_racing"].text)
        g.info["racing"].update(seen="Gran Turismo 7 · Automobilista 2", gt7Address="192.168.1.20")
        text = {r.id: r for r in self.run_check(setup_check.check_games)}["game_racing"].text
        self.assertIn("Gran Turismo 7 · Automobilista 2 is sending", text)
        self.assertIn("PlayStation at 192.168.1.20", text)

    def test_obs(self):
        self.app.manager.obs = SimpleNamespace(describe=lambda: {"on": True, "status": "waiting", "text": "OBS isn't running, or its WebSocket server is off"})
        r = self.run_check(setup_check.check_games)[0]
        self.assertEqual((r.id, r.level), ("game_obs", WARN))
        self.app.manager.obs = SimpleNamespace(describe=lambda: {"on": True, "status": "connected", "text": "Connected to OBS 30.1"})
        self.assertEqual(self.run_check(setup_check.check_games)[0].level, OK)


class Updates(Base):
    def test_up_to_date(self):
        r = self.run_check(setup_check.check_updates)
        self.assertEqual(r.level, OK)
        self.assertIn(VERSION, r.text)

    def test_newer_known(self):
        self.app.online.update = lambda: {"version": "9.9.9", "url": "x"}
        r = self.run_check(setup_check.check_updates)
        self.assertEqual((r.level, r.action["do"]), (WARN, "open_releases"))
        self.assertIn("9.9.9", r.text)

    def test_never_reached_github(self):
        self.app.online.cache = {}
        r = self.run_check(setup_check.check_updates)
        self.assertEqual((r.level, r.action["do"]), (WARN, "check_updates"))

    def test_checking_off(self):
        self.app.online.cache = {}
        self.app.config["settings"]["check_updates"] = False
        r = self.run_check(setup_check.check_updates)
        self.assertEqual(r.level, OK)
        self.assertIn("switched off", r.text)


class Files(Base):
    def test_no_backup_yet(self):
        shutil.rmtree(backups.folder_for(self.app.config.path))
        r = self.run_check(setup_check.check_backups)
        self.assertEqual(r.level, WARN)

    def test_newest_backup(self):
        folder = backups.folder_for(self.app.config.path)
        shutil.rmtree(folder)
        folder.mkdir()
        for name, days in (("config-2026-11-01.json", 28), ("config-2026-11-20.json", 9), ("notes.json", 0)):
            f = folder / name
            f.write_text("{}", encoding="utf-8")
            t = NOW - days * 86400
            os.utime(f, (t, t))
        r = self.run_check(setup_check.check_backups)
        self.assertEqual(r.level, OK)
        self.assertTrue(r.text.startswith("2 backups, the newest from "), r.text)

    def test_settings_readable(self):
        r = self.run_check(setup_check.check_settings)
        self.assertEqual(r.level, OK)
        self.assertRegex(r.text, r"readable \(\d+ (KB|bytes), last saved today at \d\d:\d\d\)")

    def test_settings_not_made_yet(self):
        self.app.config.path.unlink()
        self.assertEqual(self.run_check(setup_check.check_settings).level, OK)

    def test_settings_broken(self):
        self.app.config.path.write_text("{ not json", encoding="utf-8")
        r = self.run_check(setup_check.check_settings)
        self.assertEqual(r.level, BAD)
        self.assertIn("Backups", r.tip)

    def test_settings_brought_back_from_a_copy(self):
        self.app.config.recovered = "2026-11-20"
        r = self.run_check(setup_check.check_settings)
        self.assertEqual(r.level, WARN)
        self.assertIn("2026-11-20", r.text)

    def test_the_words_for_a_day(self):
        self.assertEqual(setup_check.ago(NOW - 3, NOW), "a moment ago")
        self.assertEqual(setup_check.ago(NOW - 300, NOW), "5 minutes ago")
        self.assertEqual(setup_check.size(2048), "2 KB")
        self.assertTrue(setup_check.day(NOW - 86400 * 40, NOW).split()[0].isdigit())


class TimeLimit(unittest.TestCase):
    def test_a_slow_check_becomes_couldnt_check_and_the_rest_stay(self):
        gate = threading.Event()
        checks = (("fast", "Fast one", lambda app, p: Result("fast", "Fast one", OK, "Fine.")),
                  ("slow", "Slow one", lambda app, p: gate.wait(10) and Result("slow", "Slow one", OK, "Too late.")),
                  ("none", "Not on", lambda app, p: None))
        began = time.monotonic()
        run = Run(None, Probes(), limit=0.3, checks=checks).start()
        self.assertTrue(run.wait(3))
        self.assertLess(time.monotonic() - began, 2)
        rows = {r.id: r for r in run.results()}
        self.assertEqual(set(rows), {"fast", "slow"})
        self.assertEqual(rows["slow"].level, UNKNOWN)
        self.assertIn("couldn't check", rows["slow"].text)
        self.assertEqual(rows["fast"].level, OK)
        gate.set()           # (it finishes now: its answer is ignored)
        time.sleep(0.1)
        self.assertEqual({r.id: r.level for r in run.results()}["slow"], UNKNOWN)

    def test_a_check_that_breaks_is_couldnt_check(self):
        def boom(app, p):
            raise RuntimeError("it broke")
        run = Run(None, Probes(), checks=(("boom", "Boom", boom),)).start()
        self.assertTrue(run.wait(3))
        r = run.results()[0]
        self.assertEqual((r.level, r.details), (UNKNOWN, ["it broke"]))

    def test_rows_show_up_as_they_come(self):
        gate = threading.Event()
        checks = (("a", "First", lambda app, p: Result("a", "First", OK, "Fine.")),
                  ("b", "Second", lambda app, p: gate.wait(5) and Result("b", "Second", WARN, "Look.")))
        run = Run(None, Probes(), checks=checks).start()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and run.state()["rows"][0]["level"] == "pending":
            time.sleep(0.01)
        state = run.state()
        self.assertTrue(state["running"])
        self.assertEqual([r["level"] for r in state["rows"]], ["ok", "pending"])
        self.assertEqual(state["text"], "")
        gate.set()
        self.assertTrue(run.wait(3))
        state = run.state()
        self.assertEqual([r["level"] for r in state["rows"]], ["ok", "warn"])
        self.assertEqual(state["counts"], {"ok": 1, "warn": 1, "bad": 0, "unknown": 0})

    def test_the_whole_run_has_a_limit_of_about_five_seconds(self):
        self.assertTrue(4 <= setup_check.LIMIT <= 6)


class TextCopy(Base):
    def test_text(self):
        self.app.add(Light("Shelf", online=False, error="Not responding"))
        self.app.remote_on()
        self.app.manager.openrgb = openrgb(status="offline")
        run = Run(self.app, probes(network_category=lambda ip: "Public")).start()
        self.assertTrue(run.wait(5))
        text = run.state()["text"]
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith(f"Glowstage {VERSION} setup check, "))
        self.assertIn("[Look at] Lights: 3 lights found, 2 answering.", lines)
        self.assertIn("    - Shelf: Not responding. " + setup_check.OFFLINE_TIPS["wled"], lines)
        self.assertIn("[Problem] OpenRGB: OpenRGB isn't running, so the lights in your PC can't be reached.", lines)
        self.assertIn("    What to do: Start OpenRGB", lines)
        self.assertIn("[OK] Screen sync: 1 display found: Main display.", lines)
        self.assertTrue(any(ln.startswith("    What to do: Your network is set to Public") for ln in lines))
        self.assertNotIn("SECRET", text)
        self.assertNotIn("?k=", text)


class FakeOpenRGB:
    def __init__(self):
        self.restarted = threading.Event()
        self.args = None

    def describe(self):
        return {"status": "offline", "path": "C:/OpenRGB/OpenRGB.exe", "message": "", "elevated": False, "pawnio": True}

    def restart(self, elevated):
        self.args = elevated
        self.restarted.set()


class ApiCalls(Base):
    def setUp(self):
        super().setUp()
        self.app.manager.openrgb = FakeOpenRGB()
        self.app.manager.search = lambda: self.did.append("search")
        self.app.online.check_now = lambda: self.did.append("check_now")
        self.did = []
        self.api = Api(self.app)

    def wait_for(self, run, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            state = self.api.setup_check_state()["result"]
            if not state["running"]:
                return state
            time.sleep(0.05)
        self.fail("the check didn't finish")

    def test_start_then_state(self):
        with mock.patch.object(setup_check, "Probes", lambda: probes()):       # (the run an api call makes: no real network or sound)
            self.assertTrue(self.api.setup_check_start()["ok"])
            first = self.api.setup_check_state()
            self.assertTrue(first["ok"])
            state = self.wait_for(None)
        self.assertEqual([r["id"] for r in state["rows"]][:2], ["lights", "openrgb"])
        self.assertTrue(all(set(r) >= {"id", "title", "level", "word", "text", "details", "action", "tip"} for r in state["rows"]))
        json.dumps(state)           # (it has to cross to the window)
        self.assertIn("setup check", state["text"])

    def test_state_without_start_starts_one(self):
        self.assertTrue(self.api.setup_check_state()["result"]["rows"])

    def test_every_action_a_result_can_offer_works_and_nothing_else(self):
        games = self.app.manager.games
        with mock.patch("glowstage.api.webbrowser.open") as opened:
            for name in setup_check.ACTIONS:
                with self.subTest(action=name):
                    self.assertTrue(self.api.setup_check_do(name)["ok"], name)
            self.assertEqual(opened.call_args.args[0].rsplit("/", 1)[-1], "releases")
        self.assertEqual(games.calls, ["cs2", "dota", "rl"])
        self.assertIn("search", self.did)
        self.assertIn("check_now", self.did)
        r = self.api.setup_check_do("format_c")
        self.assertFalse(r["ok"])

    def test_start_openrgb_is_the_normal_start_and_admin_asks_for_it(self):
        self.api.setup_check_do("start_openrgb")
        self.assertTrue(self.app.manager.openrgb.restarted.wait(3))
        self.assertIs(self.app.manager.openrgb.args, False)
        self.app.manager.openrgb.restarted.clear()
        self.api.setup_check_do("admin_openrgb")
        self.assertTrue(self.app.manager.openrgb.restarted.wait(3))
        self.assertIs(self.app.manager.openrgb.args, True)

    def test_every_action_a_check_names_is_known(self):
        source = Path(setup_check.__file__).read_text(encoding="utf-8")
        named = set(re.findall(r'act\("(\w+)"', source)) | set(re.findall(r'file_game\("\w+", "[^"]+", "[^"]+", "(\w+)"', source))
        self.assertGreaterEqual(len(named), 8)
        self.assertTrue(named <= set(setup_check.ACTIONS), named - set(setup_check.ACTIONS))

    def test_a_failed_action_says_why(self):
        def fails():
            raise ValueError("Counter-Strike 2 isn't installed on this PC")
        self.app.manager.games.connect = fails
        r = self.api.setup_check_do("game_cs2")
        self.assertFalse(r["ok"])
        self.assertIn("isn't installed", r["error"])


class Reviewed(Base):
    """What a look through the checks found: each of these was wrong before."""

    def obs(self, **over):
        info = {"on": True, "status": "connected", "text": "Connected to OBS 30.1", "scene": "Game", "scenes": ["Game", "Talk"]}
        info.update(over)
        self.app.manager.obs = SimpleNamespace(describe=lambda: info)

    def test_obs_scene_looks_start_a_new_sentence(self):
        self.obs()
        self.app.config["settings"]["obs_scenes"] = {"Game": "preset:Gaming"}
        text = self.run_check(setup_check.check_games)[0].text
        self.assertTrue(text.startswith("Connected to OBS 30.1. Scene looks: 1 of your 2 scenes"), text)

    def test_obs_with_odd_scene_looks_still_answers(self):
        self.obs()
        self.app.config["settings"]["obs_scenes"] = ["Game"]       # (a hand-edited file)
        r = self.run_check(setup_check.check_games)[0]
        self.assertEqual((r.id, r.level, r.text), ("game_obs", OK, "Connected to OBS 30.1."))

    def test_obs_with_the_wrong_password_is_about_the_password(self):
        self.obs(status="password", text="OBS didn't accept the password")
        r = self.run_check(setup_check.check_games)[0]
        self.assertEqual(r.level, WARN)
        self.assertIn("password", r.tip)
        self.assertNotIn("Start OBS", r.tip)

    def test_one_part_that_breaks_leaves_the_others(self):
        self.obs()
        self.app.manager.games = FakeGames(cs2=True)
        self.app.manager.games.describe = lambda: 1 / 0
        self.app.manager.mqtt = SimpleNamespace(describe=lambda: {"on": True, "status": "unreachable", "text": "Can't reach the broker"})
        rows = {r.id: r for r in self.run_check(setup_check.check_games)}
        self.assertEqual(rows["games"].level, UNKNOWN)
        self.assertEqual((rows["game_obs"].level, rows["game_mqtt"].level), (OK, WARN))

    def test_a_war_thunder_setting_that_is_not_a_dict_does_not_break_the_games(self):
        g = self.app.manager.games = FakeGames(cs2=True, wt=True)
        g.info["wt"] = {"on": False}
        self.assertEqual([r.id for r in self.run_check(setup_check.check_games)], ["game_cs2"])

    def test_openrgb_that_has_only_just_started_is_not_a_problem(self):
        self.app.manager.openrgb = openrgb(status="starting", message="")
        r = self.run_check(setup_check.check_openrgb)
        self.assertEqual((r.level, r.action), (WARN, None))

    def test_a_made_up_address_is_no_network(self):
        r = self.run_check(setup_check.check_network, lan_ip=lambda: "169.254.17.4")
        self.assertEqual((r.level, r.action["do"]), (BAD, "search"))

    def test_no_network_for_the_phone_does_not_say_to_switch_it_off_and_on(self):
        self.app.remote_on(url="", error="This PC isn't on a network")
        r = self.run_check(setup_check.check_remote)
        self.assertNotIn("off and on", r.tip)
        self.assertIn("Wi-Fi", r.tip)

    def test_sound_alerts_point_at_the_row_that_exists(self):
        alerts = SimpleNamespace(enabled=lambda: True, enabled_kinds=lambda: {"alarm"}, error="", missing=True, device="", listening=False)
        self.app.manager.soundalerts = alerts
        r = self.run_check(setup_check.check_sound_alerts)
        self.assertIn("Setup → Automatic → Doorbell and other sounds", r.tip)
        self.assertIn("Doorbell and other sounds", (UI / "setup.js").read_text(encoding="utf-8"))
        alerts.missing, alerts.error = False, "AI model not found"
        self.assertIn("unzip the download again", self.run_check(setup_check.check_sound_alerts).tip)

    def test_every_place_a_tip_names_is_in_setup(self):
        setup = (UI / "setup.js").read_text(encoding="utf-8")
        # (a heading, or the name of a row in Connections: PC lighting, Razer devices, ...)
        titles = re.findall(r'h\("h3", \{ text: "([^"]+)" \}\)', setup) + re.findall(r'connRow\("[\w-]+", "([^"]+)"', setup)
        headings = [h.split(" (")[0] for h in titles] + ["Lights", "App", "Schedule", "Phone remote"]
        source = Path(setup_check.__file__).read_text(encoding="utf-8")
        for run in re.findall(r"Setup((?: → [^→\".,:;{}]+)+)", source):
            first, *deeper = [part.strip() for part in run.split(" → ") if part.strip()]
            self.assertTrue(any(first.startswith(h) for h in headings), f"Setup has no section {first!r}")
            for part in deeper:
                self.assertIn('"' + part, setup, f"Setup has no row {part!r}")       # (a label starts with these words)

    def test_old_news_from_github_is_not_up_to_date(self):
        self.app.online.cache["checked"] = NOW - 10 * 86400
        r = self.run_check(setup_check.check_updates)
        self.assertEqual((r.level, r.action["do"]), (WARN, "check_updates"))
        self.app.online.cache["checked"] = NOW - 2 * 86400
        self.assertEqual(self.run_check(setup_check.check_updates).level, OK)

    def weather(self, text):
        self.app.manager.stream_targets = lambda: [(None, SimpleNamespace(effect="weather"))]
        self.app.manager.engine.weather = SimpleNamespace(describe=lambda: {"place": "Utrecht", "chosen": True, "text": text, "kind": ""})

    def test_the_weather_look_needs_the_internet_and_says_so(self):
        self.assertIsNone(self.run_check(setup_check.check_weather))          # (no light shows it: nothing to say)
        self.weather("")
        r = self.run_check(setup_check.check_weather)
        self.assertEqual(r.level, WARN)
        self.assertIn("online", r.tip)
        self.weather("Light rain, 7 °C")
        self.assertEqual(self.run_check(setup_check.check_weather).level, OK)
        self.assertIn("weather", [c[0] for c in setup_check.CHECKS])

    def test_the_copied_text_has_no_user_name_and_no_key(self):
        rows = [Result("x", "Settings file", BAD, r"The settings file can't be read ([Errno 13] Permission denied: 'C:\\Users\\Jan Jansen\\AppData\\Roaming\\Glowstage\\config.json').",
                       ["http://192.168.1.5/api/AbCdEfGhIjKlMnOpQrStUv/lights failed", "see http://192.168.1.23:49733/?k=SECRET-PHONE-KEY"],
                       tip=r"Look in C:\Users\Jan Jansen\Documents")]
        text = setup_check.as_text(rows, app=self.app)
        for leak in ("Jan", "AbCdEf", "SECRET-PHONE-KEY"):
            self.assertNotIn(leak, text)
        self.assertIn("192.168.1.5", text)          # (a local address is fine)
        self.assertIn("config.json", text)


class Window(unittest.TestCase):
    """What the window needs from this, without a browser."""

    def test_the_button_and_the_dialog_are_there(self):
        setup = (UI / "setup.js").read_text(encoding="utf-8")
        self.assertIn('text: "Check my setup", onclick: openCheck', setup)
        self.assertIn('role: "list"', setup[setup.index("function openCheck"):])
        self.assertIn('"sr-only"', setup[setup.index("function checkRow"):setup.index("function openCheck")])
        mock_js = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("[?&]check\\b", mock_js)
        for name in ("setup_check_start", "setup_check_state", "setup_check_do"):
            self.assertIn(name, mock_js)


if __name__ == "__main__":
    unittest.main()
