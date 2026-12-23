"""Odd values from the window, one table for every Api method that takes arguments.

A page a version behind (after an update, before a reload), a double click, a value typed into a
field and the browser preview's mock all send odd things: nothing, None, "40" for a number, 40.7
for a whole number, NaN, a huge number, a very long text, a list where a text is meant, the id of
a light, preset or group that is gone. Each call must come back as {"ok": True} or as a plain
error the window can show, and leave the settings readable and the app usable.

Nothing real is touched: a temp settings file, a fake light, and no OpenRGB, Razer, SteelSeries,
network search, browser, Windows setting or listener.
"""

import datetime
import inspect
import json
import logging
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module, games, manager as manager_module, mqtt, obs, sound_alerts, weather, winutil
from glowstage.api import Api
from glowstage.config import DEFAULTS, Config
from glowstage.devices.base import Device
from glowstage.devices.dmx import DmxHub
from glowstage.hotkeys import Hotkeys
from glowstage.manager import DeviceManager

HUB = "dmx:artnet:broadcast:0"      # a DMX universe the fake app has (its lights are patched with set_dmx_fixtures)
NAN, INF = float("nan"), float("inf")
NEG_INF = -INF

# What a page can send in the place of any one argument.
ODD = [None, "", "   ", "abc", "40", "-5", 40.7, -1, 0, 2 ** 40, 10 ** 30, NAN, INF, NEG_INF,
       True, "x" * 5000, [], [1, 2], ["a", "b"], {}, {"a": 1}, "no-such-id", ["no-such-id"], {"on": "yes", "brightness": "40"},
       # (shaped like a look, a list of items or a list of lights, with something wrong inside)
       {"brightness": "abc"}, {"brightness": None}, {"brightness": NAN}, {"speed": INF}, {"color": "banana"}, {"color": 5}, {"mode": "nope"},
       {"effect": None}, {"native": ["x"]}, {"palette": "x"}, {"pulse": "x"}, {"on": None, "my_colors": "red"}, {"paint": [1]},
       [None], [[]], [{}], [{"time": 5}], [{"time": "25:99", "action": "off"}], [{"time": "23:00", "action": "off", "days": ["a"]}],
       [{"exe": 5}], ["desk", None], ["desk", ["x"]], [["desk"]], [0.5, 2], [5, "front"],
       [{"start": "abc"}], [{"start": 10 ** 30, "pixels": INF}], [{"start": 1, "pixels": 10 ** 9}], [{"layout": []}],
       [{"start": 1, "fixed": []}], [{"start": 1, "fixed": {"a": "b"}}]]

# Python's own words for a mistake: never what the window should show.
PYTHONISH = re.compile(
    r"object has no attribute|object is not (subscriptable|iterable|callable)|unhashable type|"
    r"must be (str|an integer|a real number|int|real number|string|bytes)|argument must be|invalid literal|"
    r"could not convert|cannot convert|not supported between|unsupported operand|can only concatenate|"
    r"takes \d+ positional|missing \d+ required|positional argument|got an unexpected|string indices|"
    r"list indices|list index out of range|tuple index|object is not|NoneType|cannot unpack|not enough values|"
    r"too many values|is not JSON|Object of type|bad operand|argument of type|has no len|out of range for|"
    r"Cannot convert|Out of range float|math domain|is not a valid|KeyError|Traceback|^'[^']*'$|^\d+$",
    re.IGNORECASE)


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, f"Name {dev_id}")
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class FakeWindow:
    def create_file_dialog(self, *a, **k):
        return None


def snapshot_of(config) -> str:
    """Everything in the settings, compact: the same text for the same settings as config.text() gives, but
    without its indent (which makes json use its slow all-Python writer). Only for telling whether a call
    changed anything."""
    with config.lock:
        for attempt in range(5):
            try:    # (another thread may change a setting right now: then just try again)
                return json.dumps(config.data)
            except RuntimeError:
                if attempt == 4:
                    raise
                time.sleep(0.01)
    return ""


def table(m):
    """Each Api method that takes arguments, with one set of fair values for it (the odd values
    take the place of one argument at a time, and of all of them at once)."""
    preset = m.preset_names()[0]
    two = m.preset_names()[:2]
    t = {
        "get_state": [5],
        "set_stage": ["desk", [0.1, 0.6, "front"]],
        "set_schedules": [[{"time": "23:00", "days": [0, 1], "action": "off", "enabled": True},
                           {"time": "sunset", "offset": -30, "action": f"preset:{preset}"}]],
        "skip_next_schedule": [0, {"time": "23:00", "days": [0, 1], "action": "off", "enabled": True}],
        "unskip_schedule": [0, {"time": "23:00", "days": [0, 1], "action": "off", "enabled": True}],
        "schedule_once": [(datetime.datetime.now() + datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"), "off", "all"],      # (two days ahead: fair at any time of day)
        "unschedule_once": [{"time": "23:00", "days": list(range(7)), "action": "off", "enabled": True, "date": "2030-01-01"}],
        "start_sleep_timer": [5],
        "set_busy": [30],
        "start_cycle": [two, 5, False],
        "start_focus": [25, 5, 4, ""],
        "start_countdown": [10, "Tea"],
        "stop_countdown": [1],
        "done_countdown": [1],
        "start_breathe": ["calm", 3, "", ""],
        "pause_automatic": [60],
        "set_night_limit": [True, "23:00", "07:00", 30],
        "set_quiet_hours": [True, "23:00", "07:00", True, False, False],
        "set_ok_to_wake": [True, "lamp", "19:30", "07:00", [0, 1, 2, 3, 4], 8, 30],
        "set_break_reminders": [{"on": True, "every": 20}, {"on": True, "every": 60}, {"on": False, "every": 60}, ""],
        "try_break_reminder": ["look"],
        "set_sound_alerts": [{"on": True, "mic": "default", "lights": "", "kinds": {"doorbell": {"on": True, "color": "#ff0000"}}}],
        "test_sound_alert": ["doorbell"],
        "set_clap": [{"on": True, "lights": "group:Mine", "test": False}],
        "set_presence": [True, "room", [], "sunset", "17:30", "23:30"],
        "set_app_looks": [[{"exe": "photoshop.exe", "name": "Adobe Photoshop", "action": f"preset:{preset}"}]],
        "set_show_excluded": [["desk"]],
        "set_show_colors": [["#ff0000", "#00ff00"]],
        "set_show_colors_source": ["album"],
        "set_show_sync": [120],
        "set_show_input": ["default"],
        "remote_set": [True],
        "setup_check_do": ["search"],
        "restore_backup": ["config.json"],
        "remember_color": ["#ff8800"],
        "support_answer": ["later"],
        "open_link": ["https://example.com"],
        "update": [["desk"], {"on": True, "brightness": 40, "mode": "color", "color": "#336699"}, True],
        "set_locked": ["desk", True],
        "undo_to": [1],
        "paint_keys": ["desk"],
        "native_options": ["desk"],
        "apply_preset": [preset],
        "colors_from_picture": ["picture.png"],
        "read_palette_text": ["#ff8800 #00ff88", 5, 2],
        "colors_from_text": ["#ff8800 #00ff88"],
        "save_preset": ["Mine", ["desk"]],
        "rename_preset": [preset, "Renamed"],
        "move_preset": [preset, 1],
        "duplicate_preset": [preset],
        "preset_command": [preset],
        "preset_shortcut": [preset],
        "preset_code": [preset],
        "preview_code": ["abc"],
        "add_preset_from_code": ["abc", "Name"],
        "import_hue_scenes": [["hue:001788|1"]],
        "create_group": ["Desk", ["desk", "case"]],
        "rename_group": ["Mine", "Other"],
        "set_group_lights": ["Mine", ["desk"]],
        "delete_group": ["Mine"],
        "move_group": ["Mine", 1],
        "group_power": ["Mine", True],
        "group_brightness": ["Mine", 40],
        "use_look_on": ["desk", {"kind": "lights", "ids": ["case"]}, False],
        "nudge_brightness": [10],
        "delete_preset": [preset],
        "preset_uses": [preset],
        "group_uses": ["Mine"],
        "pair": ["desk"],
        "retry_lights": [["desk"]],
        "pair_nanoleaf": ["desk"],
        "set_dmx_fixtures": [HUB, [{"id": "f1", "name": "Par", "start": 1, "pixels": 1, "layout": "RGB"}]],
        "add_device": ["wled", {"host": "192.168.1.5"}],
        "rename": ["desk", "Desk lamp"],
        "set_hidden": ["desk", True],
        "identify": ["desk"],
        "set_balance": ["desk", 10, 80],
        "set_nanoleaf_touch": ["desk", True, {"tap": "lights", "up": "brighter"}],
        "set_color_order": ["desk", "GRB"],
        "color_test": ["desk", True],
        "color_test_step": ["desk"],
        "show_white": ["desk", True],
        "forget": ["desk"],
        "set_wled_segments": ["desk", True],
        "resize_zone": ["desk", 0, 10],
        "openrgb_restart": [True],
        "steelseries_set": [True, ["keyboard"]],
        "set_openrgb_option": ["auto_launch", True],
        "set_hotkey": ["toggle", "Ctrl+Alt+L"],
        "clear_hotkey": ["toggle"],
        "add_preset_hotkey": [preset],
        "remove_preset_hotkey": [preset],
        "weather_search": ["Amsterdam"],
        "automatic_switch": ["night_limit", False],
        "set_weather_place": [{"name": "Amsterdam", "lat": 52.37, "lon": 4.9}],
        "games_elite": [True],
        "games_racing": [True, 5300, 20777, 4444, ""],
        "games_lol": [True],
        "games_wt": [True, 8111, "Pilot"],
        "obs_set": [True, 4455, "both"],
        "obs_set_password": ["secret"],
        "obs_set_scenes": [{"Game": f"preset:{preset}"}],
        "mqtt_set": [True, "192.168.1.20", 1883, "user", False, ""],
        "mqtt_set_password": ["secret"],
        "razer_set": [True, ["keyboard"]],
    }
    # Every setting has a call of its own: set_setting(key, value), with the value it has now.
    for key, value in m.config["settings"].items():
        t[f"set_setting:{key}"] = [key, value]
    t["set_setting:autostart"] = ["autostart", True]
    return t


def run_names():
    """Every public Api method that takes more than self, found by looking: none can be forgotten."""
    names = []
    for name, fn in inspect.getmembers(Api, inspect.isfunction):
        if name.startswith("_"):
            continue
        if len(inspect.signature(fn.__wrapped__).parameters) > 1:
            names.append(name)
    return names


def is_int(v, lo=None, hi=None):
    return isinstance(v, int) and not isinstance(v, bool) and (lo is None or lo <= v <= hi)


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != INF


def is_text(v, most=500):
    return isinstance(v, str) and len(v) <= most


def is_hex(v):
    return isinstance(v, str) and re.fullmatch(r"#[0-9a-f]{6}", v) is not None


def is_list_of(v, test, most=500):
    return isinstance(v, list) and len(v) <= most and all(test(x) for x in v)


def is_dict_of(v, key, value, most=500):
    return isinstance(v, dict) and len(v) <= most and all(key(k) and value(x) for k, x in v.items())


def wrong(cfg):
    """What in the settings the rest of the app could not read, or ""."""
    d = cfg.data
    text = lambda v: is_text(v, 200)
    checks = {
        "names": is_dict_of(d["names"], text, lambda v: is_text(v, 40)),
        "hidden": is_list_of(d["hidden"], text),
        "locked": is_list_of(d["locked"], text),
        "show_excluded": is_list_of(d["show_excluded"], text),
        "groups": is_list_of(d["groups"], lambda g: isinstance(g, dict) and is_text(g.get("name"), 24) and is_list_of(g.get("ids"), text), 12),
        "presets": is_list_of(d["presets"], lambda p: isinstance(p, dict) and is_text(p.get("name"), 40)
                              and (not isinstance(p.get("states"), dict) or all(isinstance(s, dict) for s in p["states"].values()))),
        "schedules": is_list_of(d["schedules"], lambda s: isinstance(s, dict) and is_text(s.get("time"), 8) and is_text(s.get("action"), 100)
                                and is_list_of(s.get("days"), lambda x: is_int(x, 0, 6), 7) and isinstance(s.get("enabled"), bool)),
        "app_looks": is_list_of(d["app_looks"], lambda a: isinstance(a, dict) and is_text(a.get("exe"), 100) and is_text(a.get("action"), 100)),
        "show_layout": is_dict_of(d["show_layout"], text, lambda v: isinstance(v, list) and len(v) == 3 and is_num(v[0]) and is_num(v[1]) and 0 <= v[0] <= 1 and 0 <= v[1] <= 1),
        "show_sync": is_dict_of(d["show_sync"], lambda k: isinstance(k, str), lambda v: is_int(v, -100, 400)),
        "balance": is_dict_of(d["balance"], text, lambda v: isinstance(v, dict) and is_int(v.get("warmth"), -50, 50) and is_int(v.get("max"), 20, 100)),
        "states": is_dict_of(d["states"], text, lambda v: isinstance(v, dict) and isinstance(v.get("on"), bool) and is_int(v.get("brightness"), 0, 100)
                             and is_int(v.get("speed"), 1, 100) and is_hex(v.get("color")) and is_hex(v.get("color2")) and is_text(v.get("effect"), 100)
                             and v.get("mode") in ("color", "effect", "native")),
        "devices": is_dict_of(d["devices"], text, lambda e: isinstance(e, dict) and all(
            isinstance(f, dict) and is_int(f.get("start"), 1, 512) and is_int(f.get("pixels"), 1, 512) and f.get("layout") in ("RGB", "GRB", "RGBW", "DRGB", "DRGBW")
            and is_text(f.get("name"), 40) and is_text(f.get("id"), 40) for f in e.get("fixtures", []))),
        "openrgb": isinstance(d["openrgb"]["auto_launch"], bool) and isinstance(d["openrgb"]["elevated"], bool) and is_text(d["openrgb"]["path"], 1000)
                   and is_int(d["openrgb"]["port"], 1, 65535) and isinstance(d["openrgb"]["zone_sizes"], dict),
        "razer": isinstance(d["razer"]["on"], bool) and is_list_of(d["razer"]["types"], text, 10),
        "steelseries": isinstance(d["steelseries"]["on"], bool) and is_list_of(d["steelseries"]["types"], text, 10),
        "remote": isinstance(d["remote"]["on"], bool) and is_int(d["remote"]["port"], 0, 65535) and is_text(d["remote"]["token"], 200),
        "obs": isinstance(d["obs"]["on"], bool) and is_int(d["obs"]["port"], 1, 65535) and d["obs"]["when"] in ("stream", "record", "both") and is_text(d["obs"]["password"], 2000),
        "mqtt": isinstance(d["mqtt"]["on"], bool) and is_text(d["mqtt"]["host"], 253) and is_int(d["mqtt"]["port"], 1, 65535) and is_text(d["mqtt"]["user"], 300)
                and isinstance(d["mqtt"]["tls"], bool) and is_text(d["mqtt"]["base"], 128),
        "games": all(isinstance(d["games"][k], bool) for k in ("cs2", "lol", "dota", "rl", "elite")) and is_int(d["games"]["port"], 0, 65535)
                 and is_int(d["games"]["rl_port"], 0, 65535) and is_text(d["games"]["token"], 200)
                 and isinstance(d["games"]["wt"]["on"], bool) and is_int(d["games"]["wt"]["port"], 1024, 65535) and is_text(d["games"]["wt"]["name"], 40)
                 and isinstance(d["games"]["racing"]["on"], bool) and is_text(d["games"]["racing"]["gt7_address"], 15)
                 and all(is_int(d["games"]["racing"][k], 1024, 65535) for k in ("forza_port", "f1_port", "outgauge_port")),
    }
    for name, ok in checks.items():
        if not ok:
            return f"{name} is {d[name]!r}"[:200]
    s, defaults = d["settings"], DEFAULTS["settings"]
    for key, default in defaults.items():
        v = s.get(key)
        if key == "presence_before":
            ok = v is None or isinstance(v, dict)
        elif isinstance(default, bool):
            ok = isinstance(v, bool)
        elif isinstance(default, (int, float)):
            ok = is_num(v)
        elif isinstance(default, str):
            ok = is_text(v, 200)
        elif isinstance(default, list):
            ok = is_list_of(v, lambda x: isinstance(x, str) and len(x) <= 200, 20)
        else:
            ok = isinstance(v, dict)
        if not ok:
            return f"settings[{key!r}] is {v!r}"[:200]
    if not (is_hex(s["app_color_pick"]) and s["app_color_other"] in ("icon", "color") and s["glide"] in ("instant", "smooth", "slow")
            and s["theme"] in ("dark", "light", "system") and s["ui_zoom"] in winutil.UI_ZOOMS and s["away_lights"] in ("", "pc", "all")
            and all(is_hex(c) for c in s["recent_colors"] + s["show_colors"])):
        return "a setting that is a choice holds something else"
    return ""


def looks_ok(cfg_path, cfg):
    """What is kept must be what the rest of the app can read. Returns what's wrong, or ""."""
    try:
        json.dumps(cfg.data, allow_nan=False)
    except (ValueError, TypeError) as e:
        return f"the settings can't be written as plain JSON: {e}"
    bad = wrong(cfg)
    if bad:
        return bad
    # What was written must load again as it is (a file that can't be read is moved aside).
    cfg.save_now()
    again = Config(cfg_path)
    if again.recovered or list(cfg_path.parent.glob("*.broken-*")):
        return "the saved file does not load again"
    return ""


class ApiInputs(unittest.TestCase):
    def stubs(self):
        return [
            mock.patch.object(api_module.webbrowser, "open"),
            mock.patch.object(winutil, "set_autostart"),
            mock.patch.object(winutil, "set_frame_theme"),
            mock.patch.object(winutil, "make_command_shortcut", side_effect=OSError("no shortcut in a test")),
            mock.patch.object(weather, "search", side_effect=OSError("no network in a test")),
            mock.patch.object(manager_module, "drivers", return_value={}),
            mock.patch.object(manager_module.Discovery, "scan_now"),
            mock.patch.object(manager_module.OpenRGBProvider, "restart"),
            mock.patch.object(manager_module.OpenRGBProvider, "kill"),
            mock.patch.object(DmxHub, "connect"),      # ("Try again" for every light also tries the DMX universe: nothing is broadcast)
            mock.patch.object(games.Games, "_listen"),
            mock.patch.object(games.Games, "_unlisten"),
            mock.patch.object(obs.ObsWatcher, "_reconnect"),
            mock.patch.object(mqtt.HomeAssistant, "_restart"),
            mock.patch.object(Hotkeys, "set_enabled"),
            mock.patch.object(Hotkeys, "sync"),
            mock.patch.object(sound_alerts.SoundAlerts, "_run"),     # (switching sound alerts or clapping on must not open a microphone)
        ]

    def build(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.json"
        cfg = Config(path)
        m = DeviceManager(cfg)
        self.addCleanup(m._stop.set)
        self.addCleanup(setattr, cfg, "closed", True)
        for i, group in (("desk", "pc"), ("case", "pc"), ("lamp", "room")):
            m._register(FakeLight(i, group))
        m.update(None, {"on": True, "brightness": 60, "mode": "color", "color": "#123456"})
        m.create_group("Mine", ["desk", "lamp"])
        entry = cfg["devices"][HUB] = {"kind": "dmx", "protocol": "artnet", "host": "", "universe": 0, "label": "t", "fixtures": []}
        m.hubs[HUB] = DmxHub(HUB, entry)
        m.engine.audio.microphones = lambda: {"default": "", "inputs": []}
        for part in (m.games.lol, m.games.elite, m.games.wt):      # (no game is looked for, nothing listens)
            for call in ("start", "stop"):
                setattr(part, call, lambda *a, **k: None)
        app = SimpleNamespace(
            config=cfg, manager=m, hotkeys=Hotkeys(m), window=FakeWindow(), update_result="",
            online=mock.MagicMock(**{"update.return_value": None, "donate_links.return_value": []}),
            updater=mock.MagicMock(**{"describe.return_value": {}}),
            remote=mock.MagicMock(**{"describe.return_value": {}}),
            restart=lambda show=False: None, hide_window=lambda: None)
        return app, path

    def test_every_method_with_arguments_is_in_the_table(self):
        app, _ = self.build()
        names = {k.split(":")[0] for k in table(app.manager)}
        # (these have no argument worth testing here: they open a dialog, or only read)
        skipped = {"load_settings_file", "export_settings"}
        self.assertEqual(sorted(set(run_names()) - names - skipped), [])

    def test_odd_values_never_break_a_call_or_the_settings(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        for p in self.stubs():
            p.start()
            self.addCleanup(p.stop)
        died = []           # a thread that ends in an exception (a timer, a worker, a listener)
        was = threading.excepthook
        threading.excepthook = lambda a: died.append(f"{a.thread.name if a.thread else '?'}: {a.exc_type.__name__}: {a.exc_value}")
        self.addCleanup(setattr, threading, "excepthook", was)
        env = self.build()
        problems = []       # (method, kind of trouble, what happened, the call)
        for name, fair in table(env[0].manager).items():
            before = set(threading.enumerate())
            if died:        # (found while the method before it was being tried)
                problems.append(("a thread", "thread", died[0], "after the call before"))
                died.clear()
            tries = [("fair", fair)]
            tries += [(f"missing {len(fair) - n}", fair[:n]) for n in range(len(fair) - 1, -1, -1)]
            for i in range(len(fair)):
                for odd in ODD:
                    tries.append((f"arg {i} = {odd!r:.40}", fair[:i] + [odd] + fair[i + 1:]))
            for odd in ODD:
                tries.append((f"all = {odd!r:.40}", [odd] * len(fair)))
            for label, args in tries:
                app, path = env
                api = Api(app)
                kept, revision = snapshot_of(app.config), app.manager.revision
                found = self.one_call(api, name, label, args)
                changed = snapshot_of(app.config) != kept or app.manager.revision != revision     # (only what a call changed needs the checks)
                bad = looks_ok(path, app.config) if changed else ""
                if bad:
                    found.append((name, "kept", bad, label))
                if changed and not api.get_state()["ok"] and not any(k == "kept" for _, k, _, _ in found):
                    found.append((name, "state", "get_state fails after it: " + api.get_state()["error"], label))
                if found:
                    problems += found
                    env = self.build()       # (carry on with a fresh app, so one bad value shows up once)
            # (a thread this method started gets up to 50 ms to die in an exception; one that is already gone
            # has already been counted, so there is nothing to wait for)
            ends = time.monotonic() + 0.05
            for thread in threading.enumerate():
                if thread not in before and thread is not threading.current_thread():
                    thread.join(max(0.0, ends - time.monotonic()))
        if died:
            problems.append(("a thread", "thread", died[0], "after the last call"))
        # (one line per method and kind of trouble, with the first value that showed it)
        seen = {}
        for name, kind, what, label in problems:
            seen.setdefault((name, kind, re.sub(r"\d+", "N", what)[:60]), f"{name} [{kind}] {label}: {what[:150]}")
        self.maxDiff = None
        self.assertEqual(list(seen.values()), [])

    def test_fixtures_saved_from_the_window_patch_the_lights_of_the_universe(self):
        app, _ = self.build()
        with mock.patch.object(manager_module.DeviceManager, "_connect_async"):
            answer = Api(app).set_dmx_fixtures(HUB, [{"id": "a", "name": "Par", "start": 1, "pixels": 1, "layout": "rgb"},
                                                     {"id": "b", "start": "10", "pixels": 2.0, "layout": "GRB"}])
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(sorted(i for i in app.manager.devices if i.startswith(HUB)), [f"{HUB}:a", f"{HUB}:b"])
        saved = app.config["devices"][HUB]["fixtures"]
        self.assertEqual([(f["id"], f["name"], f["start"], f["pixels"], f["layout"]) for f in saved],
                         [("a", "Par", 1, 1, "RGB"), ("b", "Fixture 2", 10, 2, "GRB")])

    def test_a_refused_set_of_fixtures_leaves_the_universe_as_it_was(self):
        app, _ = self.build()
        api = Api(app)
        with mock.patch.object(manager_module.DeviceManager, "_connect_async"):
            api.set_dmx_fixtures(HUB, [{"id": "a", "start": 1}])
            for bad in ([{"start": 500, "pixels": 10}], [{"start": 1, "pixels": 10 ** 9}], [3], "abc", [{"start": 1, "layout": "XYZ"}]):
                self.assertFalse(api.set_dmx_fixtures(HUB, bad)["ok"], bad)
        self.assertEqual([i for i in app.manager.devices if i.startswith(HUB)], [f"{HUB}:a"])
        self.assertEqual([f["id"] for f in app.config["devices"][HUB]["fixtures"]], ["a"])

    def test_a_double_click_restarts_once(self):
        app, _ = self.build()
        app.restarts = []
        app.restart = lambda show=False: app.restarts.append(show)
        api = Api(app)
        for _ in range(3):
            api.restart_app()
        time.sleep(0.6)
        self.assertEqual(app.restarts, [True])

    def test_a_double_click_restarts_openrgb_once(self):
        app, _ = self.build()
        api = Api(app)
        started, release = threading.Event(), threading.Event()
        calls = []

        def slow(elevated):
            calls.append(elevated)
            started.set()
            release.wait(5)
        with mock.patch.object(manager_module.OpenRGBProvider, "restart", side_effect=slow):
            self.assertTrue(api.openrgb_restart(False)["ok"])
            self.assertTrue(started.wait(5))
            again = api.openrgb_restart(False)
            self.assertFalse(again["ok"])
            self.assertIn("restarting", again["error"])
            release.set()
            for _ in range(100):        # (the lock is let go when the restart is over)
                if api.openrgb_restart(False)["ok"]:
                    break
                time.sleep(0.02)
            else:
                self.fail("OpenRGB can't be restarted again")
        self.assertEqual(calls[0], False)

    def test_a_double_click_searches_and_checks_once(self):
        from glowstage.devices.discovery import Discovery
        from glowstage.online import Online
        release = threading.Event()
        runs = []
        d = Discovery(lambda found: None)
        d._scan_once = lambda: (runs.append("scan"), release.wait(5))
        o = Online(Config(Path(tempfile.mkdtemp()) / "config.json"), lambda: None)
        o._check = lambda: (runs.append("check"), release.wait(5))
        for _ in range(3):
            d.scan_now()
            o.check_now()
        time.sleep(0.2)
        release.set()
        self.assertEqual(sorted(runs), ["check", "scan"])

    def test_a_preset_that_is_gone_is_an_error_and_keeps_redo(self):
        app, _ = self.build()
        api = Api(app)
        api.apply_preset(app.manager.preset_names()[0])
        api.undo()
        self.assertTrue(app.manager.can_redo())
        answer = api.apply_preset("A preset that was just deleted")
        self.assertFalse(answer["ok"])
        self.assertIn("no such preset", answer["error"])
        self.assertTrue(app.manager.can_redo())

    def test_a_look_that_can_not_be_kept_is_refused_whole(self):
        app, _ = self.build()
        api = Api(app)
        before = {i: s.to_dict() for i, s in app.manager.states.items()}
        for bad in ({"color": "banana"}, {"brightness": "abc"}, {"brightness": None}, {"mode": "nope"}, {"on": "yes"}, {"speed": INF}):
            self.assertFalse(api.update(["desk", "case"], bad)["ok"], bad)
        self.assertEqual({i: s.to_dict() for i, s in app.manager.states.items()}, before)
        self.assertTrue(api.update(["desk"], {"brightness": "40.7", "color": " #AABBCC "})["ok"])
        self.assertEqual((app.manager.states["desk"].brightness, app.manager.states["desk"].color), (41, "#aabbcc"))
        self.assertEqual(app.manager.states["case"].brightness, before["case"]["brightness"])

    def one_call(self, api, name, label, args):
        method = getattr(api, name.split(":")[0])
        try:
            answer = method(*args)
        except BaseException as e:   # (nothing may escape @_safe)
            return [(name, "escaped", f"{type(e).__name__}: {e}", label)]
        if not (isinstance(answer, dict) and "ok" in answer):
            return [(name, "answer", repr(answer), label)]
        if not answer["ok"]:
            text = answer["error"]
            if not isinstance(text, str) or not text.strip() or PYTHONISH.search(text):
                return [(name, "pytext", repr(text), label)]
            return []
        try:
            json.dumps(answer, allow_nan=False)
        except (TypeError, ValueError) as e:
            return [(name, "answer", f"can't go to the window ({e})", label)]
        return []


if __name__ == "__main__":
    unittest.main()
