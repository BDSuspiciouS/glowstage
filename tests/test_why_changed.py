"""Why did my lights change? The last 30 changes in memory: when, what, and what did it. Each cause gives
its own words, a slider drag is one entry, effect frames are not changes, and the window asks for the list
with its own call while the state carries only the newest."""
import datetime
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import night
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.hotkeys import Hotkeys
from glowstage.manager import CHANGE_LOG, DeviceManager
from glowstage.remote import Remote
from tests import test_lock_keys as lk

ALIVE = type("Alive", (), {"is_alive": lambda self: True})()
UI = Path(__file__).parent.parent / "glowstage" / "ui"


class FakeLight(Device):
    def __init__(self, dev_id, name=None):
        super().__init__(dev_id, name or dev_id)
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, name in (("desk", "Desk"), ("lamp", "Lamp")):
            self.m._register(FakeLight(i, name))
        self.m.update(None, {"on": True, "mode": "color", "color": "#000001", "brightness": 50})
        self.m.sleep._thread = ALIVE
        self.m._changes.clear()
        self.app = type("A", (), {"manager": self.m, "config": self.config})()

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def log(self):
        return [(c["what"], c["by"]) for c in self.m.change_log()]


class Causes(Base):
    def test_nothing_changed_yet(self):
        self.assertEqual(self.m.change_log(), [])
        self.assertIsNone(self.m.last_change())

    def test_the_window_is_you(self):
        api = Api(self.app)
        api.apply_preset("Warm white")
        self.assertEqual(self.log(), [("Preset Warm white", "You, in the window")])
        entry = self.m.last_change()
        self.assertEqual(set(entry), {"at", "what", "by"})
        self.assertGreater(entry["at"], 0)

    def test_a_color_from_the_window_says_which_light(self):
        Api(self.app).update(["desk"], {"mode": "color", "color": "#ff0000"}, True)
        self.assertEqual(self.log(), [("Color on Desk", "You, in the window")])

    def test_undo_is_called_undo(self):
        self.m.remember("Color")
        self.m.update(None, {"color": "#00ff00"})
        self.m._changes.clear()
        Api(self.app).undo()
        self.assertEqual(self.log(), [("Undo", "You, in the window")])

    def test_the_phone(self):
        r = Remote(self.m, self.config, host="127.0.0.1")
        r.act({"do": "preset", "name": "Warm white"})
        self.assertEqual(self.log(), [("Preset Warm white", "Phone")])

    def test_a_link(self):
        r = Remote(self.m, self.config, host="127.0.0.1")
        r.link(["off"])
        self.assertEqual(self.log(), [("All off", "Link or Stream Deck")])

    def test_a_hotkey(self):
        Hotkeys(self.m)._pressed("lights")
        self.assertEqual(self.log(), [("All off", "Hotkey")])

    def test_the_tray(self):
        from glowstage.tray import Tray
        tray = Tray.__new__(Tray)
        tray.app = self.app
        items = {getattr(i, "text", None): i for i in tray._items()}
        items["All lights off"](None)
        self.assertEqual(self.log(), [("All off", "Tray")])

    def test_a_schedule(self):
        self.m.config.data["schedules"] = [{"time": "23:00", "days": list(range(7)), "action": "preset:Warm white", "enabled": True}]
        self.m.run_schedules(datetime.datetime(2026, 12, 1, 23, 0, 30), {})
        self.assertEqual(self.log(), [("Preset Warm white", "Schedule 23:00")])

    def test_an_automatic_look_and_its_end(self):
        a = self.m.automations
        rules = {"cs2": "game:cs2", "music": ""}
        a.step(0.0, rules, None, 0.0, cs2=True)
        a.step(100.0, rules, None, 0.0, cs2=True)
        self.assertEqual(self.log()[0], ("Game lights", "Game: Counter-Strike 2"))
        a.step(200.0, rules, None, 0.0, cs2=False)
        a.step(400.0, rules, None, 0.0, cs2=False)
        self.assertEqual(self.log()[0], ("Lights put back", "Game: Counter-Strike 2 is over"))

    def test_the_names_of_what_an_automatic_look_reacted_to(self):
        a = self.m.automations
        self.assertEqual(a.reason("video"), "Full-screen video")
        self.assertEqual(a.reason("call"), "Call")
        self.assertEqual(a.reason("music"), "Music")
        self.assertEqual(a.reason("app:spotify.exe"), "App: Spotify")

    def test_the_night_limit(self):
        day = datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
        at = datetime.datetime.now().replace(hour=23, minute=30, second=0, microsecond=0).timestamp()
        with mock.patch.object(night, "time", SimpleNamespace(time=lambda: day)):     # (configure() looks at the clock: noon, whatever the real time)
            self.m.night.configure(True, "23:00", "07:00", 30)
        self.m._changes.clear()
        self.assertTrue(self.m.night.tick(at))
        self.assertEqual(self.log(), [("Lights at most 30%", "Night limit")])

    def test_something_nobody_named_is_glowstage_itself(self):
        self.m.update(None, {"color": "#123456"})
        self.assertEqual(self.log()[0][1], "Glowstage itself")

    def test_a_cause_ends_with_its_block(self):
        with self.m.cause("Phone"):
            self.m.update(None, {"color": "#111111"})
        self.m.update(None, {"color": "#222222"})
        self.assertEqual([by for _, by in self.log()], ["Glowstage itself", "Phone"])


class TheLog(Base):
    def test_newest_first_with_a_time(self):
        for n in (2, 3, 4):
            with self.m.cause("Phone"):
                self.m.update(["desk"], {"mode": "color", "color": f"#00000{n}"} if n != 3 else {"on": False})
        entries = self.m.change_log()
        self.assertEqual([c["what"] for c in entries], ["Color on Desk", "Desk off", "Color on Desk"])
        self.assertTrue(all(isinstance(c["at"], float) for c in entries))

    def test_capped_at_thirty(self):
        for n in range(CHANGE_LOG + 12):
            with self.m.cause(f"Cause {n}"):
                self.m.update(None, {"color": f"#0000{n:02x}"})
        entries = self.m.change_log()
        self.assertEqual(len(entries), CHANGE_LOG)
        self.assertEqual(entries[0]["by"], f"Cause {CHANGE_LOG + 11}")
        self.assertEqual(entries[-1]["by"], "Cause 12")

    def test_a_slider_drag_is_one_entry(self):
        api = Api(self.app)
        for value in range(10, 60, 2):
            api.update(None, {"brightness": value}, False)
        self.assertEqual(self.log(), [("Brightness 58%", "You, in the window")])

    def test_another_change_or_cause_is_another_entry(self):
        api = Api(self.app)
        api.update(None, {"brightness": 20}, False)
        api.update(None, {"mode": "color", "color": "#ff0000"}, False)
        with self.m.cause("Phone"):
            self.m.update(None, {"brightness": 30})
        self.assertEqual(self.log(), [("Brightness 30%", "Phone"), ("Color on all lights", "You, in the window"),
                                      ("Brightness 20%", "You, in the window")])

    def test_the_same_change_after_a_pause_is_a_new_entry(self):
        with mock.patch("glowstage.manager.time.time", side_effect=[1000.0, 1010.0]):
            self.m.update(None, {"brightness": 20})
            self.m.update(None, {"brightness": 21})
        self.assertEqual(len(self.m.change_log()), 2)

    def test_a_fade_is_one_entry_however_slow(self):
        with mock.patch("glowstage.manager.time.time", side_effect=[1000.0, 1030.0, 1060.0]):
            for value in (40, 30, 20):
                with self.m.cause("Sleep timer", ramp=True):
                    self.m.update(None, {"brightness": value})
        self.assertEqual(self.log(), [("Brightness 20%", "Sleep timer")])

    def test_a_change_that_changes_nothing_is_not_logged(self):
        self.m.update(None, {"brightness": 50})
        self.assertEqual(self.m.change_log(), [])

    def test_effect_frames_and_pulses_are_not_changes(self):
        strip = lk.Keyboard("strip", "wled", 5)
        self.m._register(strip)
        strip.streaming = True
        self.m.update(["strip"], {"on": True, "mode": "effect", "effect": "rainbow"})
        self.m._changes.clear()
        self.assertTrue(self.m.stream_targets())              # (the engine really draws these lights)
        for k in range(5):
            self.m.engine._last.clear()
            self.m.engine._frame(10.0 + k)
        self.assertTrue(self.m.engine._last)
        self.m.attention.notify("#ff0000", None, 1)         # (a program's pulse goes straight to the light)
        self.assertEqual(self.m.change_log(), [])

    def test_it_is_not_saved(self):
        self.m.update(None, {"color": "#abcdef"})
        self.m.config.save_now()
        self.assertNotIn("what", json.dumps(self.config.data))


class TheWindow(Base):
    def test_the_api_gives_the_list(self):
        api = Api(self.app)
        api.apply_preset("Warm white")
        with self.m.cause("Phone"):
            self.m.set_power_all(False)
        got = api.change_log()
        self.assertTrue(got["ok"])
        self.assertEqual([(c["what"], c["by"]) for c in got["result"]], [("All off", "Phone"), ("Preset Warm white", "You, in the window")])

    def test_the_state_carries_only_the_newest(self):
        api = Api.__new__(Api)
        api._app = self.app
        api._picked_file = api._check_run = None
        for n in range(5):
            with self.m.cause(f"Cause {n}"):
                self.m.update(None, {"color": f"#0000{n:02x}"})
        newest = self.m.last_change()
        self.assertEqual(newest["by"], "Cause 4")
        self.assertNotIn("changes", self.m.live_status())
        self.assertIsInstance(newest, dict)


class TheWords(unittest.TestCase):
    def test_the_dialog_and_home_line_exist_in_the_window(self):
        app, html = (UI / "app.js").read_text(encoding="utf-8"), (UI / "index.html").read_text(encoding="utf-8")
        css, mock_js = (UI / "style.css").read_text(encoding="utf-8"), (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn('id="last-change"', html)
        self.assertIn("hidden", re.search(r'<button id="last-change"[^>]*>', html).group(0))
        self.assertIn('call("change_log")', app)
        self.assertIn('add(0, "Why did my lights change?", openChanges', app)       # (Ctrl+K finds it)
        self.assertIn('role: "list"', app[app.index("async function openChanges"):])
        self.assertIn(".last-change:focus-visible", css)
        self.assertIn("change_log:", mock_js)
        self.assertIn("lastChange", mock_js)

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_the_line_on_home(self):
        src = (UI / "app.js").read_text(encoding="utf-8").replace("\r\n", "\n")
        line = re.search(r"^const changeLine = .*$", src, re.M).group(0)
        step = re.search(r"^const stepTime = .*$", src, re.M).group(0)
        js = f"{step}\n{line}\nconsole.log(changeLine({{what: 'Look Candle', by: 'Schedule 19:00', at: 1}}))"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
        self.assertRegex(out, r"^Look Candle \S+ Schedule 19:00 \S+ \d\d:\d\d")      # (the dots between: whatever the console makes of them)


if __name__ == "__main__":
    unittest.main()
