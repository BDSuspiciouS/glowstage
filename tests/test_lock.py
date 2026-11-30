"""Leave this light alone: a locked light changes only when you change it yourself (its own switch,
slider or Color & effects, its row on the phone, a command that names it). Everything automatic and
everything for "all lights" or a group leaves it as it is."""
import datetime
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module
from glowstage import diagnostics, wallpaper
from glowstage import night as night_module
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.focus import BREAK_COLOR
from glowstage.hotkeys import Hotkeys
from glowstage.manager import DeviceManager
from glowstage.remote import Remote

T0 = 1_000_000.0
LOOK = {"on": True, "mode": "color", "color": "#123456", "brightness": 60}
ALIVE = type("Alive", (), {"is_alive": lambda self: True})()      # (timers are stepped by hand here)


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, f"Name {dev_id}")
        self.group = group
        self.online = True
        self.off = 0

    def apply(self, state):
        pass

    def power_off(self):
        self.off += 1


class Base(unittest.TestCase):
    """Two lights in the PC, three in the room, all on at 60. The bedside lamp is left alone."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("case", "pc"), ("lamp", "room"), ("strip", "room"), ("bedside", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, LOOK)
        self.m.set_locked("bedside", True)
        self.own = self.look("bedside")
        for t in (self.m.cycle, self.m.focus, self.m.sleep, self.m.wake, self.m.wallpaper, self.m.presence):
            t._thread = ALIVE

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def look(self, i):
        return self.m.states[i].to_dict()

    def assertAlone(self):
        """The bedside lamp still looks the way it did."""
        self.assertEqual(self.look("bedside"), self.own)

    def free(self):
        return ["desk", "case", "lamp", "strip"]


class Locking(Base):
    def test_it_is_kept_in_the_settings_and_shown_to_the_window(self):
        self.assertEqual(self.config.data["locked"], ["bedside"])
        self.assertEqual(self.m.snapshot()["locked"], ["bedside"])
        self.assertTrue(self.m.is_locked("bedside"))
        self.assertFalse(self.m.is_locked("lamp"))

    def test_unlocking_and_a_light_that_is_not_there(self):
        self.m.set_locked("bedside", False)
        self.assertEqual(self.m.snapshot()["locked"], [])
        with self.assertRaises(ValueError):
            self.m.set_locked("nobody", True)

    def test_locking_twice_lists_it_once(self):
        self.m.set_locked("bedside", True)
        self.assertEqual(self.config.data["locked"], ["bedside"])

    def test_a_light_that_is_gone_drops_out_of_what_the_window_sees(self):
        self.config.data["locked"] = ["bedside", "gone"]
        self.assertEqual(self.m.snapshot()["locked"], ["bedside"])

    def test_targets_leave_it_out_unless_it_is_by_hand(self):
        self.assertEqual(self.m.targets(), self.free())
        self.assertEqual(self.m.targets(["lamp", "bedside"]), ["lamp"])
        self.assertEqual(self.m.targets(["bedside"], by_hand=True), ["bedside"])
        self.assertIn("bedside", self.m.targets(None, by_hand=True))


class ByHand(Base):
    def test_its_own_controls_still_work(self):
        self.m.update(["bedside"], {"brightness": 20}, by_hand=True)
        self.assertEqual(self.look("bedside")["brightness"], 20)
        self.m.update(["bedside"], {"on": False}, by_hand=True)
        self.assertFalse(self.look("bedside")["on"])
        self.m.update(["bedside"], {"mode": "color", "color": "#ff0000", "on": True}, by_hand=True)
        self.assertEqual(self.look("bedside")["color"], "#ff0000")

    def test_naming_it_is_not_enough_without_saying_it_is_by_hand(self):
        self.m.update(["bedside", "lamp"], {"brightness": 10})
        self.assertAlone()
        self.assertEqual(self.look("lamp")["brightness"], 10)

    def test_the_window_says_which_lights_it_named(self):
        a = api_module.Api(SimpleNamespace(manager=self.m))
        self.assertTrue(a.update(["bedside"], {"brightness": 25}, True)["ok"])      # (its tile, its panel)
        self.assertEqual(self.look("bedside")["brightness"], 25)
        self.assertTrue(a.update(["bedside"], {"brightness": 70})["ok"])            # (a group of one)
        self.assertEqual(self.look("bedside")["brightness"], 25)
        self.assertTrue(a.update(None, {"brightness": 70}, True)["ok"])             # ("all lights" never names it)
        self.assertEqual(self.look("bedside")["brightness"], 25)
        self.assertEqual(self.look("lamp")["brightness"], 70)

    def test_the_window_can_lock_and_unlock(self):
        a = api_module.Api(SimpleNamespace(manager=self.m))
        self.assertTrue(a.set_locked("lamp", True)["ok"])
        self.assertTrue(self.m.is_locked("lamp"))
        self.assertTrue(a.set_locked("lamp", False)["ok"])
        self.assertFalse(self.m.is_locked("lamp"))
        self.assertFalse(a.set_locked("nobody", True)["ok"])

    def test_unlocking_gives_the_normal_behavior_back(self):
        self.m.set_locked("bedside", False)
        self.m.set_power_all(False)
        self.assertFalse(self.look("bedside")["on"])
        self.m.update(None, {"on": True})
        self.m.set_locked("bedside", True)
        self.m.set_power_all(False)
        self.assertTrue(self.look("bedside")["on"])
        self.m.set_locked("bedside", False)
        self.m.set_power_all(False)
        self.assertFalse(self.look("bedside")["on"])

    def test_an_all_light_change_that_reaches_nothing_leaves_the_preset_showing(self):
        self.config["settings"]["active_preset"] = "Cozy"
        for light in self.free():
            self.m.set_locked(light, True)
        self.m.update(None, {"brightness": 5})
        self.assertEqual(self.config["settings"]["active_preset"], "Cozy")


class AllLights(Base):
    def test_on_and_off(self):
        self.m.set_power_all(False)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [False] * 4)
        self.m.set_power_all(True)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [True] * 4)

    def test_what_all_lights_would_switch_ignores_it(self):
        self.m.set_power_all(False)
        self.assertTrue(self.look("bedside")["on"])
        self.assertFalse(self.m.any_on())           # (so the next press switches on, not off)
        self.m.set_power_all(not self.m.any_on())
        self.assertTrue(self.m.any_on())
        self.assertAlone()

    def test_brightness(self):
        self.m.update(None, {"brightness": 15})
        self.m.nudge_brightness(10)
        self.assertAlone()
        self.assertEqual(self.look("lamp")["brightness"], 25)
        self.m.set_brightness_on(40)
        self.assertAlone()
        self.assertEqual({self.look(i)["brightness"] for i in self.free()}, {40})
        self.assertEqual(self.m.brightness_on(), (40,))     # (the tray's check)

    def test_a_color_picture_spreads_over_the_other_lights(self):
        self.assertEqual(self.m.light_from_colors(["#ff0000", "#00ff00"]), 4)
        self.assertAlone()


class Groups(Base):
    def test_the_pc_and_room_switches(self):
        self.m.set_power_group("room", False)
        self.assertAlone()
        self.assertFalse(self.look("lamp")["on"])
        self.assertTrue(self.look("desk")["on"])
        self.assertTrue(self.m.group_any_on("pc"))
        self.assertFalse(self.m.group_any_on("room"))      # (only the lamp you leave alone is on)

    def test_your_own_group_leaves_it_alone_and_says_so(self):
        self.m.create_group("Bed", ["lamp", "bedside", "strip"])
        self.assertEqual(self.m.set_group_power("Bed", False), 1)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in ("lamp", "strip")], [False, False])
        self.assertEqual(self.m.set_group_power("Bed", True), 1)
        self.assertEqual(self.m.set_group_brightness("Bed", 30), 1)
        self.assertEqual(self.m.set_group_look("Bed", {"mode": "color", "color": "#00ff00"}), 1)
        self.assertAlone()
        self.assertEqual(self.look("strip")["color"], "#00ff00")

    def test_the_count_stays_true(self):
        self.m.create_group("Bed", ["lamp", "bedside", "strip"])
        self.m.set_group_power("Bed", False)
        info = self.m.groups_info()[0]
        self.assertEqual((info["lights"], info["on"], info["locked"]), (3, 1, 1))     # ("1 of 3 on", and one left alone)

    def test_the_switch_goes_by_the_lights_it_reaches(self):
        self.m.create_group("Bed", ["lamp", "bedside"])
        self.m.set_group_power("Bed", False)
        self.assertFalse(self.m.custom_any_on("Bed"))      # (the lamp you leave alone is on, but the switch turns the rest on)

    def test_a_group_of_lights_you_all_leave_alone(self):
        self.m.create_group("Mine", ["bedside"])
        with self.assertRaises(ValueError) as e:
            self.m.set_group_power("Mine", False)
        self.assertIn("left alone", str(e.exception))
        self.assertAlone()

    def test_the_window_gets_the_count(self):
        self.m.create_group("Bed", ["lamp", "bedside"])
        a = api_module.Api(SimpleNamespace(manager=self.m))
        self.assertEqual(a.group_power("Bed", False), {"ok": True, "result": 1})


class Presets(Base):
    def test_a_preset_leaves_it_as_it_is(self):
        self.m.apply_preset("Cozy")
        self.assertAlone()
        self.assertNotEqual(self.look("lamp"), {**self.own})
        self.assertEqual(self.config["settings"]["active_preset"], "Cozy")

    def test_a_preset_that_holds_it_leaves_it_too(self):
        self.m.update(["lamp", "strip"], {"color": "#ff0000"})
        self.m.save_preset("Mine")
        self.assertIn("bedside", self.config["presets"][-1]["states"])      # (saving still records it: unlocked, it counts)
        self.m.update(["bedside"], {"color": "#00ff00"}, by_hand=True)
        self.m.update(["lamp", "strip"], {"color": "#0000ff"})
        self.m.apply_preset("Mine")
        self.assertEqual(self.look("bedside")["color"], "#00ff00")
        self.assertEqual(self.look("lamp")["color"], "#ff0000")

    def test_in_turn_and_undo_do_not_touch_it(self):
        self.m.step_preset(1)
        self.assertAlone()

    def test_undo_after_a_big_change_does_not_touch_it_either(self):
        self.m.remember()
        self.m.set_power_all(False)
        self.m.update(["bedside"], {"brightness": 10}, by_hand=True)        # (changed by hand meanwhile)
        self.assertTrue(self.m.undo())
        self.assertEqual(self.look("bedside")["brightness"], 10)
        self.assertEqual([self.look(i)["on"] for i in self.free()], [True] * 4)
        self.m.redo()                                                       # (and redo)
        self.assertEqual(self.look("bedside")["brightness"], 10)
        self.assertEqual([self.look(i)["on"] for i in self.free()], [False] * 4)

    def test_looks_do_not_hold_it(self):
        self.assertNotIn("bedside", self.m.looks())
        self.m.restore_looks({**self.m.looks(), "bedside": {**self.own, "on": False}}, "")
        self.assertAlone()


class Show(Base):
    def test_it_sits_the_light_show_out(self):
        self.assertNotIn("bedside", self.m.show_lights())
        self.m.start_show()
        self.assertAlone()
        self.assertEqual({self.look(i)["effect"] for i in self.free()}, {"music_show"})
        self.assertTrue(self.m.show_running())
        self.m.stop_show()
        self.assertAlone()
        self.assertFalse(self.m.show_running())

    def test_a_light_you_leave_alone_that_plays_it_by_itself_is_not_the_show(self):
        self.m.update(["bedside"], {"mode": "effect", "effect": "music_show"}, by_hand=True)
        self.assertFalse(self.m.show_running())
        self.m.toggle_show()
        self.assertEqual(self.look("bedside")["effect"], "music_show")
        self.assertTrue(self.m.show_running())

    def test_games_and_the_screen(self):
        self.m.game_lights("game_cs2")
        self.m.screen_sync("screen")
        self.assertAlone()
        self.assertEqual({self.look(i)["effect"] for i in self.free()}, {"screen"})


class Automatic(Base):
    def test_an_automatic_look_and_its_end(self):
        a = self.m.automations
        self.config["settings"]["auto_game"] = "preset:Gaming"
        before = {i: self.look(i) for i in self.free()}
        for k in range(8):
            a.step(1000.0 + k, a.rules(), "game", 0.0)
        self.assertEqual(a.active, "game")
        self.assertAlone()
        self.assertNotEqual({i: self.look(i) for i in self.free()}, before)
        # (you change the lamp meanwhile: that isn't taking the look over)
        self.m.update(["bedside"], {"brightness": 5}, by_hand=True)
        a.step(1010.0, a.rules(), "game", 0.0)
        self.assertEqual(a.active, "game")
        for k in range(20):
            a.step(1020.0 + k, a.rules(), None, 0.0)
        self.assertIsNone(a.active)
        self.assertEqual({i: self.look(i) for i in self.free()}, before)
        self.assertEqual(self.look("bedside")["brightness"], 5)

    def test_every_look_it_can_start(self):
        a = self.m.automations
        for action in ("show", "game:lol", "game:dota", "game:rl", "game:racing", "game:cs2", "screen",
                       "screen_sound", "preset:Cozy"):
            self.assertTrue(a._do(action), action)
            self.assertAlone()

    def test_a_game_does_not_start_when_only_the_lamp_is_on(self):
        self.m.set_power_all(False)
        a = self.m.automations
        self.config["settings"]["auto_game"] = "preset:Gaming"
        for k in range(8):
            a.step(1000.0 + k, a.rules(), "game", 0.0)
        self.assertIsNone(a.active)
        self.assertAlone()


class Schedules(Base):
    def run_at(self, action):
        self.config.data["schedules"] = [{"time": "20:00", "days": list(range(7)), "action": action, "enabled": True}]
        self.m.run_schedules(datetime.datetime(2026, 11, 28, 20, 0), {})

    def test_off_and_on(self):
        self.run_at("off")
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [False] * 4)
        self.run_at("on")
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [True] * 4)

    def test_a_preset_the_show_and_a_wake_up(self):
        self.run_at("preset:Cozy")
        self.assertAlone()
        self.run_at("show")
        self.assertAlone()
        self.assertTrue(self.m.show_running())
        self.m.stop_show()
        self.run_at("wake:30")
        self.assertAlone()
        self.m.wake.cancel()


class Timers(Base):
    def test_presets_in_turn(self):
        c = self.m.cycle
        c.start(["Cozy", "Reading", "Late night"], 5, False, now=T0)
        self.assertAlone()
        for k in range(1, 5):
            self.assertTrue(c.tick(T0 + k * 300))
            self.assertAlone()
        self.assertTrue(c.active)                      # (nothing you did to the lamp ends it)
        self.m.update(["bedside"], {"brightness": 5}, by_hand=True)
        self.assertTrue(c.tick(T0 + 1801))
        self.assertTrue(c.active)

    def test_focus_timer(self):
        f = self.m.focus
        f.start(25, 5, 2, "Focus", now=T0)
        self.assertAlone()
        before = {i: self.look(i) for i in self.free()}
        self.assertTrue(f.tick(T0 + 25 * 60))
        self.assertEqual(f.phase, "break")
        self.assertAlone()
        self.assertEqual({self.look(i)["color"] for i in self.free()}, {BREAK_COLOR})     # (the break: the others go green)
        self.assertTrue(f.tick(T0 + 30 * 60))
        self.assertAlone()
        self.assertEqual(f.phase, "work")
        self.assertEqual({i: self.look(i) for i in self.free()}, before)

    def test_the_focus_timer_needs_a_light_it_may_change(self):
        self.m.set_power_all(False)
        with self.assertRaises(ValueError):
            self.m.focus.start(25, 5, 2, "", now=T0)

    def test_wallpaper_follow(self):
        w = self.m.wallpaper
        with mock.patch.object(wallpaper, "stamp", return_value=("old",)):      # (the real desktop is never read here)
            w.start(now=T0)
        with mock.patch.object(wallpaper, "stamp", return_value=("new",)), \
                mock.patch.object(wallpaper, "look", return_value=(["#ff0000", "#0000ff"], None)):
            self.assertTrue(w.tick(T0 + 20))
        self.assertAlone()
        self.assertNotEqual(self.look("lamp")["color"], "#123456")
        self.assertTrue(w.active)

    def test_someones_home(self):
        self.m.sun_times = lambda day: ("08:00", "17:00")
        p = self.m.presence
        p.configure(True, "room", [], "time", "18:00", "23:30", now=datetime.datetime(2026, 11, 28, 12).timestamp())
        self.assertNotIn("bedside", p.lights())
        p.tick(datetime.datetime(2026, 11, 28, 12).timestamp())      # (the evening hasn't begun: the room goes dark)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in ("lamp", "strip")], [False, False])

    def test_the_sleep_timer_fades_the_others_only(self):
        t = self.m.sleep
        t.start(30)
        self.assertNotIn("bedside", t._lights)
        t.tick(t.started + 15 * 60)
        self.assertAlone()
        self.assertLess(self.look("lamp")["brightness"], 60)
        t.tick(t.until)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [False] * 4)

    def test_the_sleep_timer_needs_a_light_it_may_change(self):
        self.m.set_power_all(False)
        with self.assertRaises(ValueError):
            self.m.sleep.start(30)

    def test_wake_up_leaves_it_and_does_not_count_it(self):
        w = self.m.wake
        w.start(30)
        self.assertNotIn("bedside", w._lights)
        w.tick(w.started + 20 * 60)
        self.assertAlone()
        self.assertTrue(self.look("lamp")["on"])
        w.tick(w.until)
        self.assertAlone()
        self.assertEqual(self.look("lamp")["brightness"], 100)


class Away(Base):
    def test_a_reading_lamp_stays_on_when_the_pc_locks(self):
        self.config["settings"]["away_lights"] = "all"
        self.m.away.set("locked", True)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [False] * 4)
        self.m.away.set("locked", False)
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [True] * 4)

    def test_what_is_switched_off_and_on_is_only_the_rest(self):
        self.assertEqual(sorted(self.m.away_off("all")), sorted(self.free()))
        self.assertAlone()


class Shutdown(Base):
    def test_a_light_you_leave_alone_stays_on_when_windows_shuts_down(self):
        self.m.lights_off_now()
        self.assertEqual(self.m.devices["bedside"].off, 0)
        self.assertEqual(self.m.devices["lamp"].off, 1)
        self.assertEqual(self.m.devices["desk"].off, 1)


class Startup(Base):
    def test_started_with_windows_it_is_not_switched_on_for_you(self):
        m = DeviceManager(self.config)
        self.addCleanup(m._stop.set)
        self.config["states"]["bedside"] = {**self.own, "on": False}
        self.config["states"]["lamp"] = {**self.own, "on": False}
        m.force_on = True
        for i in ("bedside", "lamp"):
            m._register(FakeLight(i))
            m._came_online(m.devices[i])
        self.assertFalse(m.states["bedside"].on)
        self.assertTrue(m.states["lamp"].on)


class NightLimit(Base):
    def test_it_keeps_no_ceiling_and_the_others_do(self):
        noon = datetime.datetime(2026, 11, 28, 12, 0).timestamp()     # (configure looks at the clock: not tonight's)
        with mock.patch.object(night_module, "time", SimpleNamespace(time=lambda: noon)):
            self.m.night.configure(True, "23:00", "07:00", 30)
        self.assertTrue(self.m.night.tick(datetime.datetime(2026, 11, 28, 23, 30).timestamp()))
        self.assertEqual(self.m.devices["lamp"].cap, 30)
        self.assertIsNone(self.m.devices["bedside"].cap)
        self.m.set_locked("lamp", True)
        self.assertIsNone(self.m.devices["lamp"].cap)
        self.m.set_locked("lamp", False)
        self.assertEqual(self.m.devices["lamp"].cap, 30)

    def test_a_light_that_comes_later_gets_it_from_its_lock(self):
        self.m.night.applied = 30
        self.assertIsNone(self.m.night.cap_for("bedside"))
        self.assertEqual(self.m.night.cap_for("lamp"), 30)


class Phone(Base):
    def setUp(self):
        super().setUp()
        self.r = Remote(self.m, self.config, host="127.0.0.1")

    def row(self, state, i):
        return next(x for x in state["lights"] if x["id"] == i)

    def test_all_lights_and_groups_leave_it_alone(self):
        self.r.act({"do": "power", "on": False})
        self.assertAlone()
        self.assertEqual([self.look(i)["on"] for i in self.free()], [False] * 4)
        self.r.act({"do": "power", "on": True})
        self.r.act({"do": "brightness", "value": 20})
        self.r.act({"do": "group", "group": "room", "on": False})
        self.r.act({"do": "group_brightness", "group": "pc", "value": 33})
        self.assertAlone()
        self.assertEqual(self.look("desk")["brightness"], 33)
        self.assertFalse(self.look("lamp")["on"])

    def test_its_own_row_works(self):
        self.r.act({"do": "light", "id": "bedside", "on": False})
        self.assertFalse(self.look("bedside")["on"])
        self.r.act({"do": "light", "id": "bedside", "on": True})
        self.r.act({"do": "light_brightness", "id": "bedside", "value": 15})
        self.assertEqual(self.look("bedside")["brightness"], 15)
        self.assertTrue(self.look("bedside")["on"])

    def test_your_own_group_and_the_look_buttons(self):
        self.m.create_group("Bed", ["lamp", "bedside"])
        self.r.act({"do": "group", "group": "g:Bed", "on": False})
        self.r.act({"do": "group_brightness", "group": "g:Bed", "value": 20})
        self.r.act({"do": "color", "color": "#ff0000"})
        self.r.act({"do": "effect", "effect": "fire"})
        self.assertAlone()

    def test_presets_and_the_show(self):
        self.r.act({"do": "preset", "name": "Cozy"})
        self.r.act({"do": "show"})
        self.assertAlone()
        self.assertTrue(self.r.state()["show"])

    def test_the_links(self):
        for parts in (["off"], ["on"], ["toggle"], ["brighter"], ["darker"], ["brightness", "30"], ["preset", "Cozy"],
                      ["color", "ff8800"], ["effect", "fire"], ["show", "start"], ["show", "stop"]):
            code, _ = self.r.link(parts)
            self.assertEqual(code, 200, parts)
            self.assertAlone()
        self.m.create_group("Bed", ["lamp", "bedside"])
        for parts in (["group", "Bed", "off"], ["group", "Bed", "toggle"], ["group", "Bed", "brightness", "40"]):
            self.assertEqual(self.r.link(parts)[0], 200, parts)
            self.assertAlone()

    def test_a_photo_leaves_it_alone(self):
        colors = ["#ff0000", "#00ff00"]
        with mock.patch("glowstage.palette.read_bytes", return_value=object()), \
                mock.patch("glowstage.palette.main_colors", return_value=colors):
            self.assertEqual(self.r.photo(b"x"), colors)
        self.assertAlone()

    def test_the_page_shows_it_and_the_big_switch_goes_by_the_others(self):
        s = self.r.state()
        self.assertTrue(self.row(s, "bedside")["locked"])
        self.assertFalse(self.row(s, "lamp")["locked"])
        self.assertEqual((s["on"], s["count"], s["free"]), (5, 5, 4))
        self.m.set_power_all(False)
        s = self.r.state()
        self.assertEqual((s["on"], s["free"], s["brightness"]), (1, 0, 0))     # (only the lamp is on: the switch says off)
        room = next(g for g in s["groups"] if g["key"] == "room")
        self.assertFalse(room["on"])

    def test_the_link_that_toggles_a_group_of_one_lamp_says_so(self):
        self.m.create_group("Mine", ["bedside"])
        code, body = self.r.link(["group", "Mine", "off"])
        self.assertEqual(code, 409)
        self.assertIn("left alone", body["error"])
        self.assertAlone()


class Hotkey(Base):
    def test_all_lights_the_groups_brightness_and_presets(self):
        hk = Hotkeys(self.m)
        with mock.patch.object(wallpaper, "look", return_value=(["#ff0000", "#0000ff"], None)):
            for action in ("lights", "lights", "pc_power", "room_power", "brighter", "darker", "next_preset",
                           "prev_preset", "preset_1", "show", "show", "wallpaper"):
                hk._pressed(action)
                self.assertAlone()


class Report(Base):
    def test_diagnostics_lists_the_lights_left_alone(self):
        app = SimpleNamespace(config=self.config, manager=self.m,
                              remote=Remote(self.m, self.config, host="127.0.0.1"))
        with mock.patch.object(diagnostics, "LOG", Path(self.tmp.name) / "none.log"):
            text = diagnostics.report(app)
        self.assertIn("Lights left alone: Name bedside", text)
        self.m.set_locked("bedside", False)
        with mock.patch.object(diagnostics, "LOG", Path(self.tmp.name) / "none.log"):
            self.assertNotIn("left alone", diagnostics.report(app))


if __name__ == "__main__":
    unittest.main()
