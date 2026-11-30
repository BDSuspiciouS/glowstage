"""An update keeps everything: settings files as older versions wrote them, loaded by the current code.

tests/fixtures/config_v0_9_9.json was written by the 0.9.9 code itself (lights with their looks, odd
preset names, groups, schedules with sunrise and sunset, hotkeys, a locked and a hidden light, the
stage layout, the phone remote, OBS, the night limit, app looks, the Setup switches), and
config_v0_9_3.json by the 0.9.3 code (before the sun schedules, groups, the remote and most
switches; with the built-in presets of that day). Each is loaded the way the app does it: Config,
a DeviceManager (fake lights, nothing real is touched) and an Api. Nothing the person set may be
lost or reset, what is new gets its default, the window's switches still accept what the file
holds, and the file saved back, a daily copy and a settings file from elsewhere all load again.
"""

import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module, backups, games, manager as manager_module, mqtt, obs, signals, weather, winutil
from glowstage.api import OWN_CALLS, Api
from glowstage.config import DEFAULTS, PRESETS_VERSION, Config
from glowstage.hotkeys import Hotkeys
from glowstage.manager import DeviceManager
from tests.test_api_inputs import FakeLight, FakeWindow, looks_ok

FIXTURES = Path(__file__).parent / "fixtures"
FILES = {"0.9.9": "config_v0_9_9.json", "0.9.3": "config_v0_9_3.json"}
# What an update may change on purpose: the built-in presets are brought up to date, and the version of them is noted.
CHANGED_ON_PURPOSE = {"presets", "settings.presets_version"}


def old(name):
    return json.loads((FIXTURES / FILES[name]).read_text(encoding="utf-8"))


def lost(before, after, where=""):
    """Everything in `before` that `after` doesn't hold with the same value (nested: a missing or changed leaf)."""
    if where in CHANGED_ON_PURPOSE:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        return [p for k, v in before.items() for p in lost(v, after.get(k, MISSING), f"{where}.{k}" if where else k)]
    return [] if before == after else [f"{where}: {before!r} became {after!r}"]


def new_keys(defaults, saved, where=""):
    """(path, default) for each setting the old file doesn't have (the sections that are filled in one by one)."""
    out = []
    for k, v in defaults.items():
        path = f"{where}.{k}" if where else k
        if k not in saved:
            out.append((path, v))
        elif isinstance(v, dict) and isinstance(saved[k], dict) and k not in ("devices", "names", "states", "sound_alerts", "zone_sizes"):
            out += new_keys(v, saved[k], path)
    return out


MISSING = object()


class Upgrade(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(api_module.webbrowser, "open"), mock.patch.object(winutil, "set_autostart"),
                  mock.patch.object(winutil, "set_frame_theme"), mock.patch.object(weather, "search", side_effect=OSError("no network")),
                  mock.patch.object(manager_module, "drivers", return_value={}), mock.patch.object(manager_module.Discovery, "scan_now"),
                  mock.patch.object(manager_module.OpenRGBProvider, "restart"), mock.patch.object(manager_module.OpenRGBProvider, "kill"),
                  mock.patch.object(games.Games, "_listen"), mock.patch.object(games.Games, "_unlisten"),
                  mock.patch.object(obs.ObsWatcher, "_reconnect"), mock.patch.object(mqtt.HomeAssistant, "_restart"),
                  mock.patch.object(Hotkeys, "set_enabled"), mock.patch.object(Hotkeys, "sync")):
            p.start()
            self.addCleanup(p.stop)

    def folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def start(self, version, with_copies=False):
        """The settings file as that version left it, opened like the app does. (path, config, manager, api, app)"""
        folder = self.folder()
        path = folder / "config.json"
        shutil.copy(FIXTURES / FILES[version], path)
        if with_copies:
            (folder / "backups").mkdir()
            for day, name in (("2026-11-20", "0.9.3"), ("2026-11-28", "0.9.9")):
                shutil.copy(FIXTURES / FILES[name], folder / "backups" / f"config-{day}.json")
        cfg = Config(path)
        self.addCleanup(setattr, cfg, "closed", True)
        m = DeviceManager(cfg)
        self.addCleanup(m._stop.set)
        for dev_id in cfg["states"]:        # (the lights that were there are there again)
            m._register(FakeLight(dev_id, "room" if dev_id in ("lamp", "hue:bridge:7") else "pc"))
        m.engine.audio.microphones = lambda: {"default": "", "inputs": []}
        app = SimpleNamespace(
            config=cfg, manager=m, hotkeys=Hotkeys(m), window=FakeWindow(), update_result="", restarts=[],
            online=mock.MagicMock(**{"update.return_value": None, "donate_links.return_value": []}),
            updater=mock.MagicMock(**{"describe.return_value": {}}), remote=mock.MagicMock(**{"describe.return_value": {}}),
            restart=lambda show=False: app.restarts.append(show), hide_window=lambda: None)
        return path, cfg, m, Api(app), app

    # ---- loading -------------------------------------------------------------------------

    def test_an_old_file_loads_whole_and_nothing_of_it_is_lost_or_reset(self):
        for version in FILES:
            with self.subTest(version):
                path, cfg, m, api, app = self.start(version)
                self.assertEqual(cfg.recovered, "")
                self.assertEqual(list(path.parent.glob("*.broken*")), [])
                self.assertEqual(lost(old(version), cfg.data), [])

    def test_the_built_in_presets_come_up_to_date_and_your_own_stay_as_they_were(self):
        for version in FILES:
            with self.subTest(version):
                _, cfg, *_ = self.start(version)
                before, after = old(version)["presets"], cfg["presets"]
                names = [p["name"] for p in after]
                self.assertEqual(len(names), len(set(names)), "a preset twice")
                for p in before:
                    if p["name"] in ("Focus", "Movie") and version == "0.9.3":
                        continue        # (still as the very first version had them: replaced by the new look)
                    self.assertIn(p, after, p["name"])
                self.assertEqual(cfg["settings"]["presets_version"], PRESETS_VERSION)
        _, cfg, *_ = self.start("0.9.3")
        by_name = {p["name"]: p for p in cfg["presets"]}
        self.assertIn("Follow the sun", by_name)        # (a built-in one added in between)
        self.assertEqual(by_name["Focus"], next(p for p in DEFAULTS["presets"] if p["name"] == "Focus"))
        self.assertIn('Mijn "avond" ☕', by_name)

    def test_what_is_new_gets_its_default(self):
        for version in FILES:
            with self.subTest(version):
                _, cfg, *_ = self.start(version)
                saved = old(version)
                missing = [(p, v) for p, v in new_keys({k: v for k, v in DEFAULTS.items() if k != "presets"},
                                                       {k: v for k, v in saved.items() if k != "presets"})
                           if p not in CHANGED_ON_PURPOSE]
                self.assertTrue(missing, "the file should lack something new")
                for path, default in missing:
                    node = cfg.data
                    for part in path.split("."):
                        node = node[part]
                    self.assertEqual(node, default, path)
        # (spot checks of what 0.9.10 brings)
        _, cfg, *_ = self.start("0.9.9")
        self.assertEqual(cfg["mqtt"], DEFAULTS["mqtt"])
        self.assertEqual(cfg["settings"]["quiet_hours"], DEFAULTS["settings"]["quiet_hours"])
        self.assertEqual(cfg["settings"]["obs_scenes"], {})
        self.assertFalse(cfg["games"]["elite"])
        self.assertEqual(cfg["games"]["racing"]["outgauge_port"], 4444)
        self.assertEqual(cfg["games"]["racing"]["forza_port"], 5301)       # (and what was set in it stays)

    def test_the_tour_is_not_shown_again_to_someone_who_used_the_app(self):
        for version in FILES:
            _, cfg, *_ = self.start(version)
            self.assertTrue(cfg["settings"]["setup_done"])

    def test_the_lights_and_the_look_they_had_come_back(self):
        _, cfg, m, api, _ = self.start("0.9.9")
        saved = old("0.9.9")
        for dev_id, state in saved["states"].items():
            if dev_id in m.devices:
                self.assertEqual({k: getattr(m.states[dev_id], k) for k in ("on", "brightness", "color", "mode")},
                                 {k: state[k] for k in ("on", "brightness", "color", "mode")}, dev_id)
        self.assertEqual(m.devices["lamp"].name, "Bed lamp \U0001f4a1")
        self.assertEqual([g["name"] for g in m.my_groups()], [g["name"] for g in saved["groups"]])
        self.assertIn("hue:bridge:7", cfg["locked"])
        self.assertIn("case", cfg["hidden"])
        self.assertEqual(sorted(m.preset_names()), sorted(p["name"] for p in cfg["presets"]))

    def test_get_state_works_and_shows_what_was_set(self):
        for version in FILES:
            with self.subTest(version):
                _, cfg, m, api, _ = self.start(version)
                state = api.get_state()
                self.assertTrue(state["ok"], state)
                state = state["result"]
                self.assertEqual(state["settings"]["theme"], cfg["settings"]["theme"])
                self.assertEqual(state["settings"]["night_limit"], cfg["settings"]["night_limit"])
                self.assertEqual(state["settings"]["hotkeys"], old(version)["settings"]["hotkeys"])
                self.assertTrue(api.get_state(state.get("revision"))["ok"])
                for call in ("get_hotkeys", "change_log"):
                    self.assertTrue(getattr(api, call)()["ok"], call)

    def test_the_hotkeys_the_schedules_and_the_looks_by_app_are_read_as_they_were(self):
        _, cfg, m, api, app = self.start("0.9.9")
        saved = old("0.9.9")
        keys = api.get_hotkeys()
        self.assertTrue(keys["ok"], keys)
        keys = keys["result"]
        self.assertEqual(cfg["settings"]["hotkey_keys"], saved["settings"]["hotkey_keys"])
        by_id = {a["id"]: a["key"] for a in keys["actions"]}
        self.assertEqual(by_id["lights"], "Ctrl+Alt+L")
        self.assertIn("preset:Mine", by_id)
        self.assertEqual(cfg["schedules"], saved["schedules"])
        sun = [s for s in cfg["schedules"] if s["time"] in ("sunrise", "sunset")]
        self.assertEqual(len(sun), 3)
        for s in cfg["schedules"]:
            m.schedule_name(s)      # (the log's name for each: no schedule of the old shape trips it)
        self.assertEqual(cfg["app_looks"], saved["app_looks"])
        self.assertEqual(cfg["show_layout"], saved["show_layout"])
        self.assertEqual(cfg["settings"]["night_limit"], {"on": True, "from": "22:30", "to": "06:45", "max": 30})

    def test_schedules_can_be_saved_again_as_they_are(self):
        _, cfg, m, api, _ = self.start("0.9.9")
        before = json.loads(json.dumps(cfg["schedules"]))
        self.assertTrue(api.set_schedules(before)["ok"])
        self.assertEqual(sorted(map(json.dumps, cfg["schedules"])), sorted(map(json.dumps, before)))

    # ---- the window's switches ----------------------------------------------------------------

    def test_every_switch_in_the_window_takes_the_value_the_old_file_holds_and_can_be_changed(self):
        for version in FILES:
            with self.subTest(version):
                _, cfg, m, api, app = self.start(version)
                for key, value in list(cfg["settings"].items()):
                    if key in OWN_CALLS:
                        continue
                    answer = api.set_setting(key, value)       # (the window sends back what it was given)
                    self.assertTrue(answer["ok"], f"{key} = {value!r}: {answer}")
                    default = DEFAULTS["settings"][key]
                    if isinstance(default, bool):              # (and a switch can be turned over)
                        answer = api.set_setting(key, not value)
                        self.assertTrue(answer["ok"], f"{key} turned over: {answer}")
                        self.assertIs(cfg["settings"][key], not value)

    def test_colour_blind_friendly_signals_is_off_in_an_old_file_and_the_window_can_switch_it(self):
        for version in FILES:
            with self.subTest(version):
                _, cfg, m, api, _ = self.start(version)
                self.assertIs(cfg["settings"]["colorblind_signals"], False)
                self.assertTrue(api.set_setting("colorblind_signals", True)["ok"])
                self.assertIs(cfg["settings"]["colorblind_signals"], True)
                self.assertTrue(signals.active(m))           # (read live: nothing to restart)
                self.assertFalse(api.set_setting("colorblind_signals", "yes")["ok"])    # (on or off, nothing else)
                self.assertTrue(api.set_setting("colorblind_signals", False)["ok"])
                self.assertFalse(signals.active(m))

    def test_a_switch_that_an_older_version_kept_as_a_number_or_text_can_still_be_changed(self):
        # (0.9.9 and older kept whatever the window sent: the check that a switch is on or off must not lock them in)
        for odd in (1, 0, "true", "false", None, "", 40):
            with self.subTest(odd=odd):
                _, cfg, m, api, _ = self.start("0.9.9")
                for key in ("flow", "soft_flashes", "hotkeys", "show_strobe", "lock_keys", "auto_show", "close_to_tray"):
                    cfg["settings"][key] = odd
                state = api.get_state()
                self.assertTrue(state["ok"], state)
                for key in ("flow", "soft_flashes", "hotkeys", "show_strobe", "lock_keys", "auto_show", "close_to_tray"):
                    self.assertTrue(api.set_setting(key, True)["ok"], key)
                    self.assertIs(cfg["settings"][key], True)
                    self.assertTrue(api.set_setting(key, False)["ok"], key)
                    self.assertIs(cfg["settings"][key], False)

    def test_the_other_calls_of_the_window_take_the_old_values_back(self):
        _, cfg, m, api, _ = self.start("0.9.9")
        s = cfg["settings"]
        self.assertTrue(api.set_night_limit(s["night_limit"]["on"], s["night_limit"]["from"], s["night_limit"]["to"], s["night_limit"]["max"])["ok"])
        self.assertTrue(api.set_show_colors(s["show_colors"])["ok"])
        self.assertTrue(api.set_show_input(s["show_input"])["ok"])
        p = s["presence"]
        self.assertTrue(api.set_presence(p["on"], p["lights"], p["groups"], p["when"], p["at"], p["off"])["ok"])
        self.assertTrue(api.set_app_looks(cfg["app_looks"])["ok"])
        self.assertTrue(api.set_show_excluded(cfg["show_excluded"])["ok"])
        for dev_id, span in cfg["show_layout"].items():
            self.assertTrue(api.set_stage(dev_id, span)["ok"], dev_id)
        self.assertTrue(api.remote_set(cfg["remote"]["on"])["ok"])
        self.assertTrue(api.obs_set(cfg["obs"]["on"], cfg["obs"]["port"], cfg["obs"]["when"])["ok"])
        self.assertTrue(api.steelseries_set(cfg["steelseries"]["on"], cfg["steelseries"]["types"])["ok"])
        self.assertTrue(api.razer_set(cfg["razer"]["on"], cfg["razer"]["types"])["ok"])
        for dev_id, b in cfg["balance"].items():
            self.assertTrue(api.set_balance(dev_id, b["warmth"], b["max"])["ok"], dev_id)
        for g in cfg["groups"]:
            shown = [i for i in g["ids"] if i in m.visible_ids()]       # (the window offers the lights that are shown)
            self.assertTrue(api.set_group_lights(g["name"], shown)["ok"], g["name"])
            self.assertTrue(api.group_power(g["name"], True)["ok"], g["name"])
        for p in cfg["presets"]:
            self.assertTrue(api.apply_preset(p["name"])["ok"], p["name"])       # (odd names too)
        racing = cfg["games"]["racing"]
        self.assertTrue(api.games_racing(racing["on"], racing["forza_port"], racing["f1_port"], racing["outgauge_port"], racing["gt7_address"])["ok"])
        self.assertTrue(api.games_wt(cfg["games"]["wt"]["on"], cfg["games"]["wt"]["port"], cfg["games"]["wt"]["name"])["ok"])
        self.assertTrue(api.games_lol(cfg["games"]["lol"])["ok"])
        self.assertTrue(api.games_elite(cfg["games"]["elite"])["ok"])
        self.assertTrue(api.set_openrgb_option("auto_launch", cfg["openrgb"]["auto_launch"])["ok"])
        self.assertTrue(api.set_openrgb_option("path", cfg["openrgb"]["path"])["ok"])
        self.assertTrue(api.openrgb_restart(cfg["openrgb"]["elevated"])["ok"])
        for action, key in cfg["settings"]["hotkey_keys"].items():
            self.assertTrue((api.set_hotkey(action, key) if key else api.clear_hotkey(action))["ok"] or action.startswith("preset:"), action)
        self.assertEqual(cfg["settings"]["hotkey_keys"]["lights"], "Ctrl+Alt+L")
        quiet = cfg["settings"]["quiet_hours"]
        self.assertTrue(api.set_quiet_hours(quiet["on"], quiet["from"], quiet["to"], quiet["baby"], quiet["scripts"], quiet["same_as_night"])["ok"])
        self.assertTrue(api.obs_set_scenes(cfg["settings"]["obs_scenes"])["ok"])
        self.assertTrue(api.set_hidden("case", False)["ok"])
        self.assertTrue(api.set_locked("hue:bridge:7", False)["ok"])
        self.assertTrue(api.set_locked("hue:bridge:7", True)["ok"])

    # ---- what 0.9.9 let through that the window's calls check now ---------------------------------

    def test_a_racing_port_of_0_9_9_that_is_outgauges_new_default_leaves_three_different_ports(self):
        # (0.9.9 had two racing ports; OutGauge's 4444 is new and may be what someone gave Forza or F1)
        for mine in ("forza_port", "f1_port"):
            with self.subTest(mine):
                folder = self.folder()
                data = old("0.9.9")
                data["games"]["racing"] = {"on": True, "forza_port": 5300, "f1_port": 20777}
                data["games"]["racing"][mine] = 4444
                (folder / "config.json").write_text(json.dumps(data), encoding="utf-8")
                cfg = Config(folder / "config.json")
                self.addCleanup(setattr, cfg, "closed", True)
                m = DeviceManager(cfg)
                self.addCleanup(m._stop.set)
                ports = m.games.racing_ports()
                self.assertEqual(len(set(ports)), 3, ports)
                self.assertEqual(ports[0 if mine == "forza_port" else 1], 4444)      # (what was set stays)
                with mock.patch.object(m.games.racing, "start"), mock.patch.object(m.games.racing, "stop"):
                    self.assertIsNone(m.games.set_racing(True, *ports))              # (and the window can save what it shows)

    def test_a_name_longer_than_the_field_allows_can_still_be_saved_over_and_kept(self):
        # (Duplicate on a 38-letter preset made "... copy", past the 40 letters the name field stops at, in every version)
        path, cfg, m, api, _ = self.start("0.9.9")
        long_name = "A preset with a rather long name copy 2 and then some"
        light_name = "A light somebody named at length by an old window"
        cfg["presets"].append({"name": long_name, "states": {"desk": dict(cfg["states"]["desk"])}})
        m.rename("desk", light_name)
        self.assertTrue(api.save_preset(long_name, None)["ok"], "saving a preset over itself")
        self.assertTrue(api.apply_preset(long_name)["ok"])
        self.assertTrue(api.rename_preset(long_name, long_name)["ok"], "a rename that changes nothing")
        self.assertTrue(api.rename("desk", light_name)["ok"], "a light's own name sent back")
        self.assertFalse(api.save_preset("x" * 41, None)["ok"], "a new long name is still refused")
        self.assertFalse(api.rename_preset(long_name, long_name + "!")["ok"], "a longer one is refused")
        self.assertFalse(api.rename("desk", light_name + "!")["ok"])
        self.assertTrue(api.rename_preset(long_name, "Short again")["ok"])
        cfg.save_now()
        self.assertEqual(Config(path).recovered, "")

    # ---- what is saved ---------------------------------------------------------------------

    def test_the_file_saved_back_is_valid_loads_again_and_still_holds_everything(self):
        for version in FILES:
            with self.subTest(version):
                path, cfg, m, api, _ = self.start(version)
                self.assertEqual(looks_ok(path, cfg), "")
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.assertTrue(backups.valid(saved))
                self.assertTrue(backups.valid(saved, loose=True))
                again = Config(path)
                self.assertEqual(again.recovered, "")
                self.assertEqual(again.data, cfg.data)
                self.assertEqual(lost(old(version), again.data), [])
                self.assertEqual(list(path.parent.glob("*.broken*")), [])
                self.assertTrue(backups.valid(json.loads(cfg.export_text())))

    def test_after_the_window_changed_things_the_old_settings_are_still_there(self):
        path, cfg, m, api, _ = self.start("0.9.9")
        self.assertTrue(api.set_setting("theme", "system")["ok"])
        self.assertTrue(api.save_preset("Brand new", None)["ok"])
        self.assertTrue(api.create_group("Another", ["desk"])["ok"])
        self.assertTrue(api.update(None, {"brightness": 25}, True)["ok"])
        cfg.save_now()
        again = json.loads(path.read_text(encoding="utf-8"))
        before = old("0.9.9")
        before["settings"]["theme"] = "system"
        self.assertEqual([p for p in lost(before, again) if not p.startswith(("states.", "settings.active_preset", "groups"))], [])
        self.assertEqual([g["name"] for g in again["groups"]][:2], [g["name"] for g in before["groups"]])
        self.assertEqual(again["groups"][:2], before["groups"])

    # ---- copies and files from elsewhere --------------------------------------------------------

    def test_every_old_daily_copy_is_listed_can_be_brought_back_and_loads(self):
        for version in FILES:
            with self.subTest(version):
                path, cfg, m, api, app = self.start("0.9.9", with_copies=True)
                listing = backups.listing(path)
                self.assertEqual(sorted(c["file"] for c in listing), ["config-2026-11-20.json", "config-2026-11-28.json"])
                self.assertTrue(all(c["ok"] for c in listing), listing)
                name = {"0.9.9": "config-2026-11-28.json", "0.9.3": "config-2026-11-20.json"}[version]
                self.assertTrue(api.restore_backup(name)["ok"])
                self.assertTrue(cfg.closed)
                self.assertTrue(any(f.name.endswith("-before.json") for f in (path.parent / "backups").iterdir()))
                time.sleep(0.5)
                self.assertEqual(app.restarts, [True])
                after = Config(path)       # (what the restart loads)
                self.assertEqual(after.recovered, "")
                self.assertEqual(lost(old(version), after.data), [])
                self.assertEqual(looks_ok(path, after), "")

    def test_a_file_from_an_older_version_can_be_loaded_and_keeps_this_pcs_own_connections(self):
        for version in FILES:
            with self.subTest(version):
                path, cfg, m, api, app = self.start("0.9.9")
                here = json.loads(json.dumps(cfg.data))
                picked = self.folder() / "My Glowstage setup.json"
                shutil.copy(FIXTURES / FILES[version], picked)
                api._picked_file = picked
                self.assertTrue(api.load_settings_file()["ok"])
                time.sleep(0.5)
                after = Config(path)
                self.assertEqual(after.recovered, "")
                for key in backups.LOCAL:       # (this PC's own)
                    self.assertEqual(after[key], here[key], key)
                self.assertEqual(after["games"]["port"], here["games"]["port"])
                self.assertEqual(after["games"]["token"], here["games"]["token"])
                rest = {k: v for k, v in old(version).items() if k not in backups.LOCAL}
                rest["games"] = {k: v for k, v in rest.get("games", {}).items() if k not in backups.LOCAL_GAMES}
                self.assertEqual(lost(rest, {**after.data, "games": after["games"]}), [])
                self.assertEqual(looks_ok(path, after), "")

    def test_a_file_from_an_older_version_is_read_when_picked_and_what_this_version_saves_is_valid(self):
        path, cfg, m, api, app = self.start("0.9.9")
        picked = self.folder() / "old.json"
        shutil.copy(FIXTURES / FILES["0.9.3"], picked)
        app.window.create_file_dialog = lambda *a, **k: [str(picked)]
        answer = api.pick_settings_file()
        self.assertTrue(answer["ok"], answer)
        self.assertTrue(answer["result"]["ok"], answer)
        self.assertEqual(answer["result"]["lights"], len(old("0.9.3")["states"]))
        # (and the file this version exports reads back as valid settings, without the keys and passwords)
        exported = json.loads(cfg.export_text())
        self.assertTrue(backups.valid(exported))
        self.assertEqual(exported["obs"]["password"], "")
        self.assertEqual(exported["remote"]["token"], "")

    def test_a_settings_file_with_a_wrong_shape_is_kept_aside_and_the_newest_copy_comes_back(self):
        path, cfg, m, api, app = self.start("0.9.9", with_copies=True)
        cfg.closed = True
        path.write_text(json.dumps({"presets": "none", "settings": []}), encoding="utf-8")
        again = Config(path)
        self.addCleanup(setattr, again, "closed", True)
        self.assertTrue(again.recovered)
        self.assertEqual(len(list(path.parent.glob("config.broken-*.json"))), 1)
        self.assertEqual(lost(old("0.9.9"), again.data), [])


if __name__ == "__main__":
    unittest.main()
