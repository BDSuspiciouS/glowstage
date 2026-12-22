"""What's switched on: one list of everything automatic that is on. Each item shows when its setting is on and not when
it is off, says it with the person's own values (an interval, a light's name, a group), what runs right now comes
first, a setting that is missing or damaged never raises, and the window asks for the list with its own call and
has a place for it on Home, in Ctrl+K and in the dialog."""
import datetime
import logging
import re
import tempfile
import unittest
from pathlib import Path

from glowstage import sound_alerts
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.overview import ITEMS, automatic_overview

ALIVE = type("Alive", (), {"is_alive": lambda self: True})()
UI = Path(__file__).parent.parent / "glowstage" / "ui"
MONDAY_NOON = datetime.datetime(2026, 11, 30, 12, 0)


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
        for i, name in (("desk", "Desk strip"), ("lamp", "Bedside lamp")):
            self.m._register(FakeLight(i, name))
        self.m.update(None, {"on": True, "mode": "color", "color": "#000001", "brightness": 50})
        self.m.sleep._thread = ALIVE
        self.s = self.config.data["settings"]

    def tearDown(self):
        for part in (self.m.countdown, self.m.sleep, self.m.cycle, self.m.focus):
            part.cancel()
        self.m._stop.set()
        self.tmp.cleanup()

    def items(self, now=MONDAY_NOON):
        return automatic_overview(self.m, now)

    def ids(self, now=MONDAY_NOON):
        return [i["id"] for i in self.items(now)]

    def one(self, id_):
        found = [i for i in self.items() if i["id"] == id_]
        self.assertEqual(len(found), 1, f"{id_} should be there once: {self.ids()}")
        return found[0]


class Empty(Base):
    def test_a_fresh_install_has_nothing_automatic_on(self):
        self.assertEqual(self.items(), [])

    def test_every_item_has_an_id_a_title_a_line_and_a_place(self):
        self.s.update({"auto_game": "preset:Gaming", "attention": True, "hotkeys": True})
        for i in self.items():
            self.assertEqual(sorted(i), ["detail", "go", "id", "off", "title"])      # (all three have a switch)
            self.assertIs(i["off"], True)
            self.assertTrue(all(isinstance(i[k], str) and i[k] for k in i if k != "off"), i)

    def test_no_item_is_in_the_list_twice(self):
        self.assertEqual(len(ITEMS), len(set(ITEMS)))


class Reacting(Base):
    def test_a_look_for_a_full_screen_game_names_the_preset(self):
        self.assertNotIn("auto_game", self.ids())
        self.s["auto_game"] = "preset:Gaming"
        got = self.one("auto_game")
        self.assertIn("Gaming", got["detail"])
        self.assertEqual(got["go"], "auto_game")
        self.s["auto_game"] = ""
        self.assertNotIn("auto_game", self.ids())

    def test_video_and_call_looks(self):
        self.s.update({"auto_video": "screen", "auto_call": "preset:Focus"})
        self.assertIn("Screen sync", self.one("auto_video")["detail"])
        self.assertIn("Focus", self.one("auto_call")["detail"])

    def test_on_air_says_stream_or_record(self):
        self.s["auto_live"] = "preset:Focus"
        self.config.data["obs"]["when"] = "stream"
        self.assertIn("you stream:", self.one("auto_live")["detail"])
        self.config.data["obs"]["when"] = "both"
        self.assertIn("stream or record", self.one("auto_live")["detail"])

    def test_obs_scenes_count_only_the_scenes_with_a_look(self):
        self.s["obs_scenes"] = {"Gameplay": "preset:Gaming", "Chat": ""}
        got = self.one("obs_scenes")
        self.assertIn("Gameplay", got["detail"])
        self.assertNotIn("Chat", got["detail"])
        self.assertEqual(got["go"], "obs-scenes")

    def test_a_look_per_app_names_the_apps(self):
        self.config.data["app_looks"] = [{"exe": "photoshop.exe", "name": "Adobe Photoshop", "action": "preset:Focus"}]
        got = self.one("app_looks")
        self.assertIn("Adobe Photoshop", got["detail"])
        self.assertIn("1 app", got["detail"])

    def test_games_that_are_switched_on(self):
        self.config.data["games"]["lol"] = True
        self.config.data["games"]["wt"] = {"on": True, "port": 8111, "name": ""}
        got = self.one("games")
        self.assertIn("League of Legends", got["detail"])
        self.assertIn("War Thunder", got["detail"])
        self.assertNotIn("Dota", got["detail"])
        self.assertEqual(got["go"], "game-lol")

    def test_music_and_stepping_away(self):
        self.s["auto_show"] = True
        self.s["away_lights"] = "pc"
        self.assertEqual(self.one("auto_show")["go"], "auto_show")
        self.assertIn("PC's lights", self.one("away_lights")["detail"])
        self.s["away_lights"] = "all"
        self.assertIn("all your lights", self.one("away_lights")["detail"])
        self.s["away_lights"] = "something else"
        self.assertNotIn("away_lights", self.ids())

    def test_pulses_for_programs_name_the_lights(self):
        self.s["attention"] = True
        self.assertIn("all lights", self.one("attention")["detail"])
        self.s["attention_lights"] = "light:desk"
        self.s["attention_glow"], self.s["attention_glow_light"] = True, "lamp"
        got = self.one("attention")["detail"]
        self.assertIn("Desk strip", got)
        self.assertIn("Bedside lamp", got)
        self.s["attention_lights"] = "group:Gaming corner"
        self.assertIn("the group Gaming corner", self.one("attention")["detail"])

    def test_a_light_that_is_gone_is_said_so(self):
        self.s.update({"net_watch": True, "net_watch_light": "gone"})
        self.assertIn("a light that isn't here", self.one("net_watch")["detail"])

    def test_sound_alerts_list_the_kinds_that_are_on(self):
        kinds = {k.key: {"on": k.key == "dog"} for k in sound_alerts.KINDS}
        self.s["sound_alerts"] = {"on": True, "mic": "default", "lights": "light:lamp", "kinds": kinds}
        got = self.one("sound_alerts")
        self.assertIn("Dog barking pulses on Bedside lamp.", got["detail"])
        self.assertNotIn("doorbell", got["detail"].lower())
        self.assertIn("Bedside lamp", got["detail"])
        self.s["sound_alerts"]["on"] = False
        self.assertNotIn("sound_alerts", self.ids())

    def test_the_muted_microphone_on_a_key_and_a_light(self):
        self.s["mic_mute_key"] = "scroll"
        self.assertEqual(self.one("mic_mute")["detail"], "The Scroll Lock key shows when the microphone is muted.")
        self.s["mic_mute_light"] = "lamp"
        got = self.one("mic_mute")["detail"]
        self.assertIn("Scroll Lock", got)
        self.assertIn("Bedside lamp", got)
        self.s["mic_mute_call"] = True
        self.assertIn("a program uses it", self.one("mic_mute")["detail"])

    def test_the_keyboard_ones_show_when_on(self):
        for key, id_, go in (("lock_keys", "lock_keys", "lock-keys"), ("volume_keys", "volume_keys", "volume-keys"),
                             ("timer_keys", "timer_keys", "timer-keys"), ("game_keys", "game_keys", "game-keys"),
                             ("hotkey_keys_glow", "hotkey_glow", "hotkey-glow")):
            with self.subTest(key=key):
                self.assertNotIn(id_, self.ids())
                self.s[key] = True
                self.assertEqual(self.one(id_)["go"], go)

    def test_lock_keys_say_which(self):
        self.s["lock_keys"] = True
        self.s["lock_keys_which"] = ["caps"]
        self.assertIn("Caps Lock", self.one("lock_keys")["detail"])
        self.assertNotIn("Num Lock", self.one("lock_keys")["detail"])


class Clock(Base):
    def setUp(self):
        super().setUp()
        self.config.data["schedules"] = [
            {"time": "19:30", "days": [0, 1, 2, 3, 4, 5, 6], "action": "preset:Cozy", "enabled": True},
            {"time": "23:00", "days": [0, 1, 2, 3, 4, 5, 6], "action": "off", "enabled": True}]

    def test_schedules_count_and_say_which_is_next(self):
        got = self.one("schedules")
        self.assertIn("2 schedules", got["detail"])
        self.assertIn("Next: Cozy at 19:30.", got["detail"])
        self.assertEqual(got["go"], "schedules")

    def test_next_after_the_last_one_of_the_day_is_tomorrows(self):
        late = datetime.datetime(2026, 11, 30, 23, 30)
        got = [i for i in self.items(late) if i["id"] == "schedules"][0]
        self.assertIn("Next: Cozy at 19:30 tomorrow.", got["detail"])

    def test_next_looks_at_the_days_each_one_runs(self):
        self.config.data["schedules"] = [{"time": "07:00", "days": [4], "action": "on", "enabled": True}]
        self.assertIn("Next: All on at 07:00 on Friday.", self.one("schedules")["detail"])

    def test_a_paused_schedule_does_not_count(self):
        self.config.data["schedules"][0]["enabled"] = False
        self.assertIn("1 schedule.", self.one("schedules")["detail"])
        self.assertIn("Next: All off at 23:00", self.one("schedules")["detail"])
        self.config.data["schedules"][1]["enabled"] = False
        self.assertNotIn("schedules", self.ids())

    def test_a_sun_time_follows_the_sun(self):
        self.m.sun_times = lambda day: ("07:10", "16:45")
        self.config.data["schedules"] = [{"time": "sunset", "offset": -30, "days": [0, 1, 2, 3, 4, 5, 6], "action": "preset:Focus", "enabled": True}]
        self.assertIn("Next: Focus at 16:15.", self.one("schedules")["detail"])

    def test_a_wake_up_schedule_is_its_own_item(self):
        self.assertNotIn("wake_up", self.ids())
        self.config.data["schedules"].append({"time": "07:00", "days": [0, 1, 2, 3, 4], "action": "wake:30", "enabled": True})
        got = self.one("wake_up")
        self.assertIn("30 minutes", got["detail"])
        self.assertIn("07:00", got["detail"])

    def test_the_night_limit_uses_the_hours_and_the_top(self):
        self.assertNotIn("night_limit", self.ids())
        self.s["night_limit"] = {"on": True, "from": "22:00", "to": "06:30", "max": 25}
        got = self.one("night_limit")
        self.assertIn("22:00", got["detail"])
        self.assertIn("06:30", got["detail"])
        self.assertIn("25%", got["detail"])
        self.assertEqual(got["go"], "night-limit")
        self.s["night_skip_until"] = 4102444800      # (not tonight)
        self.assertIn("Skipped tonight", self.one("night_limit")["detail"])

    def test_quiet_hours_use_the_nights_hours_when_they_are_the_same(self):
        self.s["quiet_hours"] = {"on": True, "from": "23:00", "to": "07:00", "baby": True, "scripts": False, "same_as_night": False}
        self.assertIn("23:00 to 07:00", self.one("quiet_hours")["detail"])
        self.s["night_limit"] = {"on": True, "from": "21:15", "to": "06:00", "max": 30}
        self.s["quiet_hours"]["same_as_night"] = True
        self.assertIn("21:15 to 06:00", self.one("quiet_hours")["detail"])

    def test_ok_to_wake_names_the_lamp(self):
        self.s["ok_to_wake"] = {"on": True, "light": "lamp", "bed": "19:30", "wake": "07:15", "days": [0, 1], "dim": 8, "minutes": 30}
        got = self.one("ok_to_wake")["detail"]
        self.assertIn("Bedside lamp", got)
        self.assertIn("19:30", got)
        self.assertIn("07:15", got)

    def test_break_reminders_say_which_kinds_and_how_often(self):
        self.s["break_reminders"] = {"look": {"on": True, "every": 30}, "stand": {"on": False, "every": 60},
                                     "water": {"on": True, "every": 90}, "lights": "group:Desk"}
        got = self.one("break_reminders")["detail"]
        self.assertIn("Look away every 30 minutes", got)
        self.assertIn("drink water every 90 minutes", got)
        self.assertNotIn("stand up", got)
        self.assertIn("the group Desk", got)
        self.assertEqual(self.one("break_reminders")["go"], "break-reminders")

    def test_someone_is_home_and_new_year(self):
        self.s["presence"] = {"on": True, "lights": "room", "groups": [], "when": "time", "at": "18:00", "off": "23:15"}
        got = self.one("presence")["detail"]
        self.assertIn("18:00", got)
        self.assertIn("23:15", got)
        self.s["newyear_countdown"] = True
        self.assertIn("23:59:50 on 31 December 2026", self.one("newyear")["detail"])
        self.assertEqual(self.one("newyear")["go"], "newyear")


class Connections(Base):
    def test_each_connection_when_on(self):
        self.config.data["remote"]["on"] = True
        self.config.data["mqtt"].update({"on": True, "host": "192.168.1.20"})
        self.s.update({"hotkeys": True, "auto_update": True})
        got = {i["id"]: i for i in self.items()}
        self.assertEqual(got["remote"]["go"], "phone")
        self.assertIn("192.168.1.20", got["mqtt"]["detail"])
        self.assertEqual(got["mqtt"]["go"], "mqtt")
        self.assertEqual(got["hotkeys"]["go"], "hotkeys")
        self.assertEqual(got["auto_update"]["go"], "auto-update")

    def test_the_phone_link_and_the_key_are_never_in_a_line(self):
        self.config.data["remote"].update({"on": True, "token": "secret-token", "port": 51234})
        self.config.data["mqtt"].update({"on": True, "host": "broker", "password": "hunter2", "user": "me"})
        text = " ".join(i["detail"] + i["title"] for i in self.items())
        for word in ("secret-token", "hunter2", "51234"):
            self.assertNotIn(word, text)

    def test_the_off_ones_are_not_listed(self):
        self.assertEqual({"remote", "mqtt", "hotkeys", "auto_update"} & set(self.ids()), set())

    def test_checking_for_updates_is_not_automatic_changing(self):
        self.s["check_updates"] = True
        self.assertNotIn("check_updates", self.ids())
        self.assertEqual(self.items(), [])


class Running(Base):
    def test_what_runs_now_is_first_then_the_rest_in_order(self):
        self.s.update({"auto_game": "preset:Gaming", "hotkeys": True, "night_limit": {"on": True, "from": "23:00", "to": "07:00", "max": 30}})
        self.config.data["schedules"] = [{"time": "19:30", "days": [0, 1, 2, 3, 4, 5, 6], "action": "preset:Cozy", "enabled": True}]
        self.m.countdown.start(5, "Tea")
        self.m.sleep.start(30)
        self.assertEqual(self.ids(), ["countdown", "sleep", "auto_game", "schedules", "night_limit", "hotkeys"])

    def test_a_countdown_says_its_name(self):
        self.m.countdown.start(5, "Tea")
        got = self.one("countdown")
        self.assertIn("Tea", got["detail"])
        self.assertEqual(got["go"], "home:#countdown")
        self.m.countdown.cancel()
        self.assertNotIn("countdown", self.ids())

    def test_the_sleep_timer_says_when_it_ends(self):
        self.m.sleep.start(30)
        got = self.one("sleep")
        end = datetime.datetime.fromtimestamp(self.m.sleep.until).strftime("%H:%M")
        self.assertIn(end, got["detail"])
        self.assertEqual(got["go"], "home:#sleep-timer")
        self.m.sleep.cancel()
        self.assertNotIn("sleep", self.ids())

    def test_presets_in_turn_say_how_many_and_how_often(self):
        names = self.m.preset_names()[:3]
        self.m.cycle.start(names, 10)
        got = self.one("cycle")
        self.assertIn("3 presets", got["detail"])
        self.assertIn("every 10 minutes", got["detail"])
        self.assertEqual(got["go"], "presets:#take-turns")

    def test_the_focus_timer_is_listed(self):
        self.m.focus.start(25, 5, 2, "")
        self.assertEqual(self.one("focus")["go"], "home:#focus-timer")

    def test_a_pause_of_the_automatic_looks(self):
        self.assertNotIn("paused", self.ids())
        until = self.m.automations.pause(60)
        got = self.one("paused")
        self.assertIn(datetime.datetime.fromtimestamp(until).strftime("%H:%M"), got["detail"])
        self.m.automations.resume()
        self.assertNotIn("paused", self.ids())

    def test_the_light_show_while_it_plays(self):
        self.m.update(None, {"on": True, "mode": "effect", "effect": "music_show"})
        got = self.one("show")
        self.assertEqual(got["go"], "page:show")
        self.assertEqual(self.ids()[0], "show")


class Damaged(Base):
    def setUp(self):
        super().setUp()
        logging.disable(logging.CRITICAL)       # (a part that can't be worked out is logged: not needed in the test output)
        self.addCleanup(logging.disable, logging.NOTSET)

    def test_odd_settings_never_raise_and_count_as_off(self):
        junk = [None, 5, "x", [], {}, [1, 2], {"on": "yes"}, True, {"on": True, "from": 3}]
        keys = [k for k in self.s if k not in ("presets_version",)]
        for value in junk:
            with self.subTest(value=value):
                for k in keys:
                    self.s[k] = value
                for k in ("games", "remote", "mqtt", "obs", "schedules", "app_looks"):
                    self.config.data[k] = value
                self.assertIsInstance(self.items(), list)
        self.config.data["settings"] = None
        self.assertIsInstance(self.items(), list)

    def test_missing_settings_count_as_off(self):
        for k in ("auto_game", "attention", "hotkeys", "night_limit", "break_reminders", "sound_alerts"):
            self.s.pop(k, None)
        for k in ("games", "remote", "mqtt", "schedules", "app_looks"):
            self.config.data.pop(k, None)
        self.assertEqual(self.items(), [])

    def test_a_damaged_schedule_is_skipped_and_the_others_count(self):
        self.config.data["schedules"] = ["nonsense", {"time": "99:99", "action": "off"}, {"time": "19:30", "days": "all", "action": "on"},
                                         {"time": "20:00", "days": [0, 1, 2, 3, 4, 5, 6], "action": "preset:Cozy", "enabled": True}]
        self.assertIsInstance(self.one("schedules")["detail"], str)

    def test_a_part_that_fails_leaves_out_one_item_only(self):
        self.s.update({"hotkeys": True, "auto_update": True})
        self.m.reminders = None
        self.s["break_reminders"] = {"look": {"on": True, "every": 20}}
        self.assertEqual(self.ids(), ["hotkeys", "auto_update"])


class TheCall(Base):
    def test_the_api_gives_the_list(self):
        self.s["hotkeys"] = True
        app = type("A", (), {"manager": self.m, "config": self.config})()
        got = Api(app).automatic_overview()
        self.assertTrue(got["ok"], got)
        self.assertEqual([i["id"] for i in got["result"]], ["hotkeys"])

    def test_the_api_gives_an_empty_list_when_nothing_is_on(self):
        app = type("A", (), {"manager": self.m, "config": self.config})()
        self.assertEqual(Api(app).automatic_overview(), {"ok": True, "result": []})


class Everything(Base):
    def test_with_everything_on_each_item_points_to_a_place_that_is_there(self):
        self.s.update({
            "auto_game": "preset:Gaming", "auto_video": "screen", "auto_call": "preset:Focus", "auto_live": "preset:Focus",
            "obs_scenes": {"Gameplay": "preset:Gaming"}, "auto_show": True, "away_lights": "pc", "attention": True,
            "sound_alerts": {"on": True, "mic": "default", "lights": "", "kinds": {}}, "mic_mute_key": "scroll", "net_watch": True,
            "net_watch_light": "desk", "lock_keys": True, "volume_keys": True, "timer_keys": True, "game_keys": True,
            "hotkey_keys_glow": True, "night_limit": {"on": True, "from": "23:00", "to": "07:00", "max": 30},
            "quiet_hours": {"on": True, "from": "23:00", "to": "07:00", "baby": True, "scripts": False, "same_as_night": False},
            "ok_to_wake": {"on": True, "light": "lamp", "bed": "19:30", "wake": "07:00", "days": [0], "dim": 8, "minutes": 30},
            "break_reminders": {"look": {"on": True, "every": 20}, "stand": {"on": True, "every": 60}, "water": {"on": True, "every": 60}, "lights": ""},
            "presence": {"on": True, "lights": "room", "groups": [], "when": "sunset", "at": "17:30", "off": "23:30"},
            "newyear_countdown": True, "hotkeys": True, "auto_update": True})
        self.config.data["schedules"] = [{"time": "07:00", "days": [0], "action": "wake:30", "enabled": True}]
        self.config.data["app_looks"] = [{"exe": "photoshop.exe", "name": "Photoshop", "action": "preset:Focus"}]
        self.config.data["games"]["cs2"] = True
        self.config.data["remote"]["on"] = True
        self.config.data["mqtt"]["on"] = True
        self.m.countdown.start(5, "Tea")
        self.m.sleep.start(30)
        self.m.cycle.start(self.m.preset_names()[:2], 5)
        self.m.automations.pause(60)
        got = self.items()
        self.assertGreaterEqual(len(got), 30)
        ids = [i["id"] for i in got]
        self.assertEqual(len(ids), len(set(ids)))
        setup = (UI / "setup.js").read_text(encoding="utf-8")
        for i in got:
            with self.subTest(item=i["id"]):
                if not i["go"].startswith(("home:", "presets:", "page:")):
                    self.assertIn(f'"{i["go"]}"', setup)       # (as data-find, or as the key of a row that marks itself)
        self.assertEqual(ids[:4], ["countdown", "sleep", "cycle", "paused"])

    def test_every_item_of_the_list_is_tried(self):
        self.assertGreaterEqual(len(ITEMS), 38)


class TheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (UI / "app.js").read_text(encoding="utf-8")
        cls.part = cls.app[cls.app.index("/* ===== What's switched on"):cls.app.index("/* ===== end of What's switched on")]

    def test_home_has_a_line_that_opens_a_dialog(self):
        html = (UI / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="automatic-line"', html)
        self.assertIn('aria-haspopup="dialog"', html[html.index('id="automatic-line"') - 40:html.index('id="automatic-line"') + 200])
        self.assertIn("automatic-line", self.app)
        self.assertIn("automaticCount", self.part)

    def test_the_dialog_has_the_empty_state_and_the_change_links(self):
        self.assertIn("Nothing automatic is on. Your lights change only when you change them.", self.part)
        self.assertIn('"automatic_overview"', self.part)
        self.assertIn("closeModal();", self.part)
        self.assertIn("jumpToAutomatic", self.part)
        self.assertIn('text: "Settings"', self.part)       # (the rows without a switch; the others go by their name)
        self.assertIn('"aria-label": `Settings: ${it().title}`', self.part)
        self.assertIn('"aria-label": `${it().title}: open its setting`', self.part)
        self.assertIn('role: "list"', self.part)
        self.assertIn("openModal(", self.part)

    def test_the_jumps_know_the_places(self):
        self.assertIn('"page:show"', self.part)
        self.assertIn("findSetting(where)", self.part)
        for place in ("home:#countdown", "home:#focus-timer", "home:#sleep-timer", "presets:#take-turns"):
            self.assertIn(place, (Path(__file__).parent.parent / "glowstage" / "overview.py").read_text(encoding="utf-8"))
        html = (UI / "index.html").read_text(encoding="utf-8")
        for ident in ("countdown", "focus-timer", "sleep-timer", "take-turns", "breathe", "home-notes"):
            self.assertIn(f'id="{ident}"', html + self.app)

    def test_ctrl_k_has_an_entry(self):
        self.assertIn('add(0, "What\'s switched on", openAutomatic', self.app)

    def test_the_new_jumps_exist_in_setup_and_in_ctrl_k(self):
        setup = (UI / "setup.js").read_text(encoding="utf-8")
        commands = (UI / "commands.js").read_text(encoding="utf-8")
        for go in ("schedules", "night-limit", "presence", "phone", "game-cs2"):
            with self.subTest(go=go):
                self.assertIn(f'"{go}"', setup)
                self.assertIn(f'go: "{go}"', commands)

    def test_the_preview_has_the_list(self):
        mock = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("automatic_overview:", mock)
        self.assertIn("automaticCount", mock)

    def test_no_exclamation_marks_in_the_words(self):
        source = (Path(__file__).parent.parent / "glowstage" / "overview.py").read_text(encoding="utf-8")
        for text in (self.part, source):
            self.assertIsNone(re.search(r"[A-Za-z.]!", text))


if __name__ == "__main__":
    unittest.main()
