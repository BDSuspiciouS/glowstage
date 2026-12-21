"""A schedule that changes slowly into a preset ("Late night over 30 minutes"), and a wake-up that ends
on a preset ("Wake-up, then Focus").

The glide steps the lights like the sleep timer and the wake-up do. Here: it reaches the preset exactly
at its end, the steps are small, effects get their look at the start (dim) and then brighten, a light
that is switched off comes on at 1 %, a light the preset switches off dims and goes off, a change by
hand ends the glide for that light (and keeps it), a new glide or a preset replaces it, the night limit
and the lights you leave alone behave as for a preset applied now, Undo puts back the lights as they
were before it, the log has one entry, a wake-up glides into its preset and a preset that is gone just
ends it, the entries are checked strictly, and the window has the selects.

No real devices and no real clock: the lights are fakes, the glide's clock is a number the test moves,
and every date and time is fixed. Nothing is started (the threads are stood in for)."""
import datetime
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import glide, night
from glowstage.colors import hex_to_rgb
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.overview import automatic_overview
from glowstage.wake import FINAL

UI = Path(__file__).parent.parent / "glowstage" / "ui"
EVERY = list(range(7))
T0 = 1_000_000.0                                    # (the glide's clock: only differences matter)
MON = datetime.datetime(2026, 11, 30, 12, 0)
EVENING = datetime.datetime(2026, 11, 30, 21, 30, 10)

BEFORE = {"on": True, "mode": "color", "color": "#ff8000", "brightness": 80}
NIGHT = {"on": True, "mode": "color", "color": "#2040ff", "brightness": 20}


def preset(name, look=None, **more):
    return {"name": name, **({"all": look} if look else {}), **more}


PRESETS = [
    preset("Late night", states={"lamp": NIGHT, "strip": NIGHT, "case": NIGHT}),
    preset("Focus", {"on": True, "mode": "color", "color": "#eaf1ff", "brightness": 90}),
    preset("Fire", {"on": True, "mode": "effect", "effect": "rainbow", "brightness": 60}),
    preset("Dark", {"on": False}),
]


class FakeLight(Device):
    def __init__(self, dev_id, group="room", fps=30):
        super().__init__(dev_id, dev_id)
        self.group = group
        self.online = True
        self.max_fps = fps

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    lights = (("lamp", "room", 30), ("strip", "room", 30), ("case", "pc", 30))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.config.data["presets"] = [dict(p) for p in PRESETS]
        self.m = DeviceManager(self.config)
        self.now = T0
        clock = mock.patch.object(glide, "time", SimpleNamespace(time=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)
        for i, group, fps in self.lights:
            self.m._register(FakeLight(i, group, fps))
        self.m.update(None, dict(BEFORE))
        self.g = self.m.glide
        self.g._thread = type("Alive", (), {"is_alive": lambda self: True})()      # steps by hand here
        self.m.wake._thread = type("Alive", (), {"is_alive": lambda self: True})()
        self.m.sleep._thread = type("Alive", (), {"is_alive": lambda self: True})()
        self.fired = {}
        self.m.sun_times = lambda day: ("07:00", "17:30")

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def st(self, i):
        return self.m.states[i]

    def begin(self, name="Late night", minutes=30, **more):
        self.now = T0
        self.assertTrue(self.g.start(name, minutes * 60, by="Schedule test", now=T0, **more))

    def at(self, seconds):
        self.now = T0 + seconds
        return self.g.tick(self.now)

    def run_to(self, seconds, every=glide.STEP, watch=("lamp",)):
        """Tick every `every` seconds up to `seconds`; the looks of the lights watched, one per tick."""
        seen = []
        t = every
        while t <= seconds:
            self.at(t)
            seen.append([(self.st(i).color, self.st(i).brightness) for i in watch])
            t += every
        return seen


class GlideToThePreset(Base):
    def test_it_reaches_the_preset_exactly_at_its_end(self):
        self.begin()
        self.assertTrue(self.g.active)
        self.at(15 * 60)
        mid = self.st("lamp")
        self.assertTrue(20 < mid.brightness < 80)
        self.assertNotEqual(mid.color, "#2040ff")
        self.at(30 * 60 - 1)
        self.assertTrue(self.g.active)
        self.at(30 * 60)
        for i in ("lamp", "strip", "case"):
            self.assertEqual((self.st(i).color, self.st(i).brightness, self.st(i).on), ("#2040ff", 20, True), i)
        self.assertFalse(self.g.active)

    def test_nothing_changes_at_the_start_it_begins_where_the_lights_are(self):
        self.begin()
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#ff8000", 80))

    def test_the_preset_shows_from_the_start_and_the_end_is_saved_the_way_is_not(self):
        self.begin()
        self.assertEqual(self.config["settings"]["active_preset"], "Late night")
        self.at(10 * 60)
        self.assertEqual(self.config["states"]["lamp"]["brightness"], 80)
        self.assertEqual(self.config["states"]["lamp"]["color"], "#ff8000")
        self.at(30 * 60)
        self.assertEqual(self.config["states"]["lamp"]["brightness"], 20)
        self.assertEqual(self.config["states"]["lamp"]["color"], "#2040ff")
        self.assertEqual(self.config["settings"]["active_preset"], "Late night")

    def test_the_steps_are_small(self):
        for minutes in (5, 30):
            self.setUp_again()
            self.begin(minutes=minutes)
            seen = self.run_to(minutes * 60 - glide.STEP)
            before = [("#ff8000", 80)] + [s[0] for s in seen]
            for (c1, b1), (c2, b2) in zip(before, before[1:]):
                self.assertLessEqual(abs(b1 - b2), 1, (minutes, b1, b2))
                self.assertLessEqual(max(abs(x - y) for x, y in zip(hex_to_rgb(c1), hex_to_rgb(c2))), 5, (minutes, c1, c2))
            self.assertEqual(sorted((b for _, b in before), reverse=True), [b for _, b in before])   # (down all the way, never back)

    def setUp_again(self):
        self.tearDown()
        self.setUp()

    def test_a_pc_that_slept_through_it_ends_it_at_once(self):
        self.begin()
        self.at(5 * 3600)
        self.assertFalse(self.g.active)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#2040ff", 20))

    def test_a_light_that_already_looks_like_it_is_left_as_it_is(self):
        self.m.update(["lamp"], dict(NIGHT))
        before = self.m.touches("lamp")
        self.begin()
        self.run_to(10 * 60)
        self.assertEqual(self.m.touches("lamp"), before)

    def test_wifi_lights_get_fewer_steps(self):
        self.setUp_with((("fast", "room", 30), ("wifi", "room", 10)))
        self.begin("Focus", minutes=5)
        changes = {"fast": 0, "wifi": 0}
        last = {i: self.st(i).brightness for i in changes}
        for t in range(5, 300, 5):
            self.at(t)
            for i in changes:
                if self.st(i).brightness != last[i]:
                    changes[i] += 1
                    last[i] = self.st(i).brightness
        self.assertGreater(changes["fast"], 5)
        self.assertLess(changes["wifi"], changes["fast"])
        self.assertLessEqual(changes["wifi"], 300 // int(glide.SLOW_STEP))
        self.at(300)
        self.assertEqual((self.st("wifi").color, self.st("wifi").brightness), ("#eaf1ff", 90))

    def setUp_with(self, lights):
        self.lights = lights
        self.setUp_again()
        self.m.update(None, {**BEFORE, "brightness": 30})

    def test_lights_the_preset_does_not_set_are_left_alone(self):
        self.config.data["presets"].append({"name": "Only lamp", "states": {"lamp": dict(NIGHT)}})
        self.begin("Only lamp")
        self.assertEqual(set(self.g._lights), {"lamp"})
        self.at(30 * 60)
        self.assertEqual(self.st("strip").brightness, 80)

    def test_a_preset_that_is_gone_starts_nothing(self):
        self.assertFalse(self.g.start("Nothing like it", 600, now=T0))
        self.assertFalse(self.g.active)
        self.assertEqual(self.m.undo_history()["steps"], [])


class Looks(Base):
    def test_an_effect_look_comes_at_the_start_dim_and_brightens(self):
        self.m.update(["lamp"], {"on": False})
        self.m.update(["strip"], {"brightness": 30})
        self.begin("Fire")
        self.assertEqual((self.st("lamp").mode, self.st("lamp").effect, self.st("lamp").on, self.st("lamp").brightness),
                         ("effect", "rainbow", True, 1))                       # (a light that was off wakes at 1 %)
        self.assertEqual((self.st("strip").mode, self.st("strip").brightness), ("effect", 30))      # (its own brightness, it was dimmer than the preset)
        self.assertEqual(self.st("case").brightness, 60)                        # (brighter than the preset: no jump up)
        self.at(15 * 60)
        self.assertTrue(20 < self.st("lamp").brightness < 40)
        self.assertEqual(self.st("lamp").mode, "effect")
        self.at(30 * 60)
        self.assertEqual({self.st(i).brightness for i in ("lamp", "strip", "case")}, {60})
        self.assertEqual(self.st("lamp").effect, "rainbow")

    def test_the_effect_look_is_the_exact_preset_at_the_end(self):
        self.begin("Fire")
        self.at(30 * 60)
        want = self.st("lamp").patched({"mode": "effect", "effect": "rainbow", "brightness": 60, "my_colors": []})
        self.assertEqual(self.st("lamp"), want)

    def test_a_light_that_is_off_comes_on_at_one_percent_in_the_color(self):
        self.m.update(["lamp"], {"on": False})
        self.begin()
        lamp = self.st("lamp")
        self.assertEqual((lamp.on, lamp.color, lamp.brightness), (True, "#2040ff", 1))
        self.at(30 * 60)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#2040ff", 20))

    def test_a_light_the_preset_switches_off_dims_and_goes_off_at_the_end(self):
        self.begin("Dark")
        self.assertTrue(self.st("lamp").on)
        self.at(15 * 60)
        self.assertTrue(self.st("lamp").on)
        self.assertTrue(1 < self.st("lamp").brightness < 80)
        self.at(30 * 60)
        self.assertFalse(self.st("lamp").on)
        self.assertFalse(self.config["states"]["lamp"]["on"])

    def test_a_light_that_was_off_stays_off_for_an_off_preset(self):
        self.m.update(["lamp"], {"on": False})
        self.begin("Dark")
        self.at(15 * 60)
        self.assertFalse(self.st("lamp").on)
        self.at(30 * 60)
        self.assertFalse(self.st("lamp").on)

    def test_a_light_showing_an_effect_gets_the_plain_color_dim_first(self):
        self.m.update(["lamp"], {"mode": "effect", "effect": "rainbow", "brightness": 70})
        self.begin("Late night")
        self.assertEqual((self.st("lamp").mode, self.st("lamp").color, self.st("lamp").brightness), ("color", "#2040ff", 20))
        self.at(30 * 60)
        self.assertEqual((self.st("lamp").mode, self.st("lamp").brightness), ("color", 20))


class ByHandAndReplaced(Base):
    def test_a_change_by_hand_ends_the_glide_for_that_light_and_is_kept(self):
        self.begin()
        self.at(10 * 60)
        self.m.update(["lamp"], {"color": "#00ff00", "brightness": 55})
        self.at(20 * 60)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#00ff00", 55))
        self.assertTrue(self.st("strip").brightness < 60)             # (the others go on)
        self.assertNotIn("lamp", self.g._lights)
        self.at(30 * 60)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#00ff00", 55))
        self.assertEqual((self.st("strip").color, self.st("strip").brightness), ("#2040ff", 20))

    def test_the_preset_no_longer_shows_once_you_changed_a_light(self):
        self.begin()
        self.at(10 * 60)
        self.m.update(["lamp"], {"brightness": 55})
        self.at(11 * 60)
        self.assertEqual(self.config["settings"]["active_preset"], "")
        self.at(30 * 60)
        self.assertEqual(self.config["settings"]["active_preset"], "")

    def test_it_ends_when_every_light_was_changed(self):
        self.begin()
        self.at(5 * 60)
        self.m.update(None, {"brightness": 50})
        self.assertFalse(self.at(6 * 60))
        self.assertFalse(self.g.active)

    def test_switching_a_light_off_by_hand_counts_too(self):
        self.begin()
        self.at(5 * 60)
        self.m.update(["lamp"], {"on": False})
        self.at(20 * 60)
        self.assertFalse(self.st("lamp").on)

    def test_a_second_glide_replaces_the_first_from_where_the_lights_are(self):
        self.begin("Late night", 30)
        self.at(15 * 60)
        halfway = self.st("lamp").brightness
        self.now = T0 + 15 * 60
        self.assertTrue(self.g.start("Focus", 15 * 60, by="Schedule two", now=self.now))
        self.assertEqual(self.g.preset, "Focus")
        self.assertEqual(self.st("lamp").brightness, halfway)         # (no jump)
        self.now = T0 + 15 * 60 + 15 * 60
        self.g.tick(self.now)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#eaf1ff", 90))
        self.assertEqual(self.config["settings"]["active_preset"], "Focus")
        self.assertFalse(self.g.active)

    def test_a_preset_applied_meanwhile_replaces_it(self):
        self.begin("Late night", 30)
        self.at(10 * 60)
        self.m.apply_preset("Focus")
        self.assertFalse(self.g.active)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#eaf1ff", 90))
        self.assertFalse(self.at(30 * 60))
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#eaf1ff", 90))

    def test_a_wake_up_or_a_sleep_timer_started_meanwhile_replaces_it(self):
        self.begin()
        self.m.sleep.start(30)
        self.assertFalse(self.g.active)
        self.m.sleep.cancel()
        self.begin()
        self.m.wake.start(15)
        self.assertFalse(self.g.active)


class NightLockedAndHeld(Base):
    def test_a_locked_light_is_left_alone(self):
        self.m.set_locked("lamp", True)
        self.begin()
        self.assertEqual(set(self.g._lights), {"strip", "case"})
        self.at(30 * 60)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#ff8000", 80))
        self.assertEqual(self.st("strip").brightness, 20)

    def test_a_light_that_gets_locked_meanwhile_is_left_alone_from_then_on(self):
        self.begin()
        self.at(10 * 60)
        self.m.set_locked("lamp", True)
        kept = (self.st("lamp").color, self.st("lamp").brightness)
        self.at(30 * 60)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), kept)
        self.assertEqual(self.st("strip").brightness, 20)

    def test_the_lamp_ok_to_wake_holds_is_left_alone(self):
        with mock.patch.object(self.m.oktowake, "held_ids", return_value={"strip"}):
            self.begin()
            self.assertEqual(set(self.g._lights), {"lamp", "case"})
            self.at(30 * 60)
        self.assertEqual(self.st("strip").brightness, 80)
        self.assertEqual(self.st("lamp").brightness, 20)

    def test_a_lamp_held_meanwhile_gets_no_more_steps(self):
        self.begin()
        self.at(10 * 60)
        kept = self.st("strip").brightness
        with mock.patch.object(self.m.oktowake, "held_ids", return_value={"strip"}):
            self.at(20 * 60)
            self.at(30 * 60)
        self.assertEqual(self.st("strip").brightness, kept)
        self.assertEqual(self.st("lamp").brightness, 20)


class TheNightLimit(unittest.TestCase):
    """The ceiling is the light's own (Device.cap): the glide changes what the light is set to and
    the ceiling keeps what is sent under it, as for a preset applied now."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.config.data["presets"] = [dict(p) for p in PRESETS]
        self.day = datetime.datetime(2026, 11, 28, 12).timestamp()
        self.late = datetime.datetime(2026, 11, 28, 23, 30).timestamp()
        for patcher in (mock.patch.object(night, "time", SimpleNamespace(time=lambda: self.day)),
                        mock.patch.object(glide, "time", SimpleNamespace(time=lambda: T0))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.m = DeviceManager(self.config)

        class Lamp(Device):
            shown = []
            changed = threading.Event()

            def show_color(self, rgb, state):
                self.shown.append((rgb, state.brightness))

            def power_off(self):
                pass

        self.lamp = Lamp("lamp", "lamp")
        self.lamp.online = True
        self.lamp.shown = []
        self.m._register(self.lamp)
        self.m.update(None, dict(BEFORE))
        self.m.glide._thread = type("Alive", (), {"is_alive": lambda self: True})()

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def settle(self):
        for _ in range(300):
            if not self.m.workers["lamp"].busy:
                break
            threading.Event().wait(0.01)

    def test_what_is_sent_stays_under_the_ceiling_and_the_light_keeps_the_preset(self):
        self.m.night.configure(True, "23:00", "07:00", 30)
        self.m.night.tick(self.late)
        self.assertEqual(self.lamp.cap, 30)
        self.settle()
        self.lamp.shown.clear()
        self.assertTrue(self.m.glide.start("Focus", 600, now=T0))
        self.m.glide.tick(T0 + 300)
        self.m.glide.tick(T0 + 600)
        self.settle()
        self.assertTrue(self.lamp.shown)
        self.assertEqual(self.m.states["lamp"].brightness, 90)           # (your preset is kept ...)
        self.assertEqual(self.lamp.cap, 30)
        self.assertLessEqual(max(b for _, b in self.lamp.shown), 30)      # (... and the light never gets more than the ceiling)


class UndoAndLog(Base):
    def test_one_undo_step_puts_the_lights_back_as_they_were_before(self):
        before, preset_before = self.m.looks(), self.config["settings"]["active_preset"]
        self.begin()
        for t in range(5, 30 * 60 + 1, 60):
            self.at(t)
        self.at(30 * 60)
        steps = self.m.undo_history()["steps"]
        self.assertEqual(len(steps), 1)
        self.assertIn("Late night", steps[0]["what"])
        self.assertTrue(self.m.undo())
        self.assertEqual(self.m.looks(), before)
        self.assertEqual(self.config["settings"]["active_preset"], preset_before)
        self.assertEqual(self.m.undo_history()["steps"], [])

    def test_undo_in_the_middle_of_it_puts_them_back_too(self):
        before = self.m.looks()
        self.begin()
        self.at(10 * 60)
        self.assertTrue(self.m.undo())
        self.assertEqual(self.m.looks(), before)

    def test_the_log_has_one_entry_for_the_whole_glide(self):
        self.begin()
        for t in range(5, 30 * 60 + 1, 5):
            self.at(t)
        mine = [c for c in self.m.change_log() if c["by"] == "Schedule test"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["what"], "Preset Late night")

    def test_a_wake_ups_glide_has_no_undo_step_of_its_own(self):
        self.m.update(None, {"on": False})
        self.m.wake.start(15, then="Focus")
        self.m.wake.tick(self.m.wake.until)
        self.assertEqual(self.m.undo_history()["steps"], [])


class FromTheSchedule(Base):
    def put(self, **more):
        item = {"time": "21:30", "days": list(EVERY), "action": "preset:Late night", "enabled": True, **more}
        self.m.set_schedules([item], now=MON)

    def test_an_entry_over_thirty_minutes_starts_a_glide_not_a_jump(self):
        self.put(over=30)
        self.m.run_schedules(EVENING, self.fired)
        self.assertTrue(self.g.active)
        self.assertEqual(self.g.preset, "Late night")
        self.assertEqual(self.g.until - self.g.started, 30 * 60)
        self.assertEqual(self.st("lamp").brightness, 80)
        self.assertEqual(self.config["settings"]["active_preset"], "Late night")

    def test_the_log_names_the_schedule(self):
        self.put(over=30)
        self.m.run_schedules(EVENING, self.fired)
        self.now = self.g.started + 600
        self.g.tick(self.now)
        self.assertTrue(any(c["by"] == "Schedule 21:30 over 30 min" for c in self.m.change_log()))

    def test_one_undo_step_for_the_entry(self):
        self.put(over=15)
        self.m.run_schedules(EVENING, self.fired)
        self.assertEqual(len(self.m.undo_history()["steps"]), 1)

    def test_an_entry_without_over_is_a_plain_preset_as_before(self):
        self.put()
        self.m.run_schedules(EVENING, self.fired)
        self.assertFalse(self.g.active)
        self.assertEqual(self.st("lamp").brightness, 20)

    def test_the_same_moment_does_not_start_it_twice(self):
        self.put(over=30)
        self.m.run_schedules(EVENING, self.fired)
        started = self.g.started
        self.g.started = self.g.started - 100
        self.m.run_schedules(EVENING + datetime.timedelta(seconds=15), self.fired)
        self.assertEqual(self.g.started, started - 100)

    def test_someones_home_mode_runs_none_of_it(self):
        self.put(over=30)
        self.config.data["settings"]["presence"] = {"on": True}
        self.assertTrue(self.m.presence.active)
        self.m.run_schedules(EVENING, self.fired)
        self.assertFalse(self.g.active)

    def test_a_skipped_moment_does_not_glide(self):
        self.put(over=30)
        self.m.config.data["schedules"][0]["skip"] = "2026-11-30"
        self.m.run_schedules(EVENING, self.fired)
        self.assertFalse(self.g.active)
        self.assertNotIn("skip", self.m.config.data["schedules"][0])

    def test_the_skip_kept_when_the_list_is_saved_again(self):
        self.put(over=30)
        self.m.config.data["schedules"][0]["skip"] = "2026-12-05"
        entry = dict(self.m.config.data["schedules"][0])
        self.m.set_schedules([entry], now=MON)
        self.assertEqual(self.m.config.data["schedules"][0].get("skip"), "2026-12-05")
        self.assertEqual(self.m.config.data["schedules"][0]["over"], 30)

    def test_the_window_can_skip_such_an_entry(self):
        self.put(over=30)
        entry = dict(self.m.config.data["schedules"][0])
        self.assertEqual(self.m.skip_next_schedule(0, entry, MON), {"skip": "2026-11-30"})


class WakeThenPreset(Base):
    def setUp(self):
        super().setUp()
        self.m.update(None, {"on": False})
        self.w = self.m.wake

    def finish_wake(self, then="Focus"):
        self.w.start(15, then=then)
        self.base = self.w.until
        self.w.tick(self.base)

    def test_after_the_bright_warm_white_the_lights_glide_into_the_preset(self):
        self.finish_wake()
        self.assertFalse(self.w.active)
        self.assertTrue(self.g.active)
        self.assertEqual(self.g.preset, "Focus")
        self.assertEqual(self.g.until - self.g.started, glide.THEN_SECONDS)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), (FINAL, 100))
        self.now = self.base + 30
        self.g.tick(self.now)
        self.assertTrue(90 < self.st("lamp").brightness < 100)
        self.assertNotEqual(self.st("lamp").color, FINAL)
        self.now = self.base + 60
        self.g.tick(self.now)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), ("#eaf1ff", 90))
        self.assertFalse(self.g.active)

    def test_only_the_lights_that_woke_you(self):
        self.finish_wake()
        self.assertEqual(set(self.g._lights), {"lamp", "strip"})
        self.now = self.base + 60
        self.g.tick(self.now)
        self.assertFalse(self.st("case").on)

    def test_a_light_you_changed_during_the_wake_up_is_not_taken(self):
        self.w.start(15, then="Focus")
        self.w.tick(self.w.started + 60)
        self.m.update(["strip"], {"color": "#00ff00"})
        self.w.tick(self.w.until)
        self.assertEqual(set(self.g._lights), {"lamp"})

    def test_without_then_it_ends_as_before(self):
        self.finish_wake(then="")
        self.assertFalse(self.g.active)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), (FINAL, 100))

    def test_a_preset_that_was_deleted_ends_it_as_before(self):
        self.w.start(15, then="Focus")
        self.m.delete_preset("Focus")
        self.w.tick(self.w.until)
        self.assertFalse(self.g.active)
        self.assertEqual((self.st("lamp").color, self.st("lamp").brightness), (FINAL, 100))

    def test_a_renamed_preset_is_followed(self):
        self.m.set_schedules([{"time": "07:00", "days": EVERY, "action": "wake:15", "then": "Focus", "enabled": True}], now=MON)
        self.m.rename_preset("Focus", "Deep work")
        self.assertEqual(self.m.config.data["schedules"][0]["then"], "Deep work")

    def test_the_entry_starts_the_wake_up_with_its_preset(self):
        self.m.set_schedules([{"time": "07:00", "days": EVERY, "action": "wake:15", "then": "Focus", "enabled": True}], now=MON)
        self.m.run_schedules(datetime.datetime(2026, 11, 30, 6, 45, 10), self.fired)
        self.assertTrue(self.w.active)
        self.assertEqual(self.w.then, "Focus")

    def test_cancelling_the_wake_up_forgets_the_preset(self):
        self.w.start(15, then="Focus")
        self.w.cancel()
        self.assertEqual(self.w.then, "")
        self.assertFalse(self.g.active)


class Validation(Base):
    def saved(self, *items):
        self.m.set_schedules(list(items), now=MON)
        return self.config.data["schedules"]

    def entry(self, action, **more):
        return {"time": "21:30", "days": EVERY, "action": action, "enabled": True, **more}

    def refused(self, item, words):
        before = [dict(s) for s in self.config.data.get("schedules") or []]
        with self.assertRaises(ValueError) as caught:
            self.saved(item)
        self.assertIn(words, str(caught.exception))
        self.assertEqual(self.config.data.get("schedules") or [], before)       # (nothing was changed)

    def test_every_choice_is_accepted(self):
        for minutes in (5, 15, 30, 60):
            self.assertEqual(self.saved(self.entry("preset:Focus", over=minutes))[0]["over"], minutes)

    def test_now_is_the_default_and_leaves_the_old_shape(self):
        for item in (self.entry("preset:Focus"), self.entry("preset:Focus", over=0)):
            self.assertNotIn("over", self.saved(item)[0])

    def test_other_minutes_are_refused(self):
        for bad in (1, 10, 45, 90, -5, 2.5, "30", True, None, [30]):
            self.refused(self.entry("preset:Focus", over=bad), "5, 15, 30 or 60")

    def test_only_a_preset_changes_slowly(self):
        for action in ("off", "on", "show", "wake:30", "sleep:30"):
            self.refused(self.entry(action, over=30), "Only a preset can change slowly")

    def test_then_is_kept_for_a_wake_up(self):
        self.assertEqual(self.saved(self.entry("wake:30", then="Focus"))[0]["then"], "Focus")
        self.assertEqual(self.saved(self.entry("wake:30", then="  Focus "))[0]["then"], "Focus")

    def test_nothing_is_the_default_and_leaves_the_old_shape(self):
        for then in ("", None, "  "):
            self.assertNotIn("then", self.saved(self.entry("wake:30", then=then))[0])
        self.assertNotIn("then", self.saved(self.entry("wake:30"))[0])

    def test_a_preset_that_is_gone_is_still_saved_so_the_rest_can_be(self):
        self.assertEqual(self.saved(self.entry("wake:30", then="Old sunrise"))[0]["then"], "Old sunrise")

    def test_then_is_text_and_only_for_a_wake_up(self):
        for bad in (5, True, ["Focus"], {"a": 1}):
            self.refused(self.entry("wake:30", then=bad), "Choose a preset for after the wake-up")
        for action in ("off", "preset:Focus", "sleep:15"):
            self.refused(self.entry(action, then="Focus"), "Only a wake-up can end on a preset")
        self.refused(self.entry("wake:30", then="x" * 300), "too long")

    def test_a_refused_list_leaves_the_old_entries_unchanged(self):
        self.saved(self.entry("preset:Focus", over=15))
        good = [dict(s) for s in self.config.data["schedules"]]
        with self.assertRaises(ValueError):
            self.m.set_schedules([self.entry("preset:Focus", over=7)], now=MON)
        self.assertEqual(self.config.data["schedules"], good)

    def test_the_other_fields_stay_as_they_were(self):
        item = self.saved(self.entry("preset:Focus", over=30, date="12-24"))[0]
        self.assertEqual((item["over"], item["date"], item["time"], item["action"]), (30, "12-24", "21:30", "preset:Focus"))
        item = self.saved({**self.entry("off", lights="room")})[0]
        self.assertEqual(item["lights"], "room")


class Words(Base):
    def put(self, *items):
        self.m.set_schedules(list(items), now=MON)

    def text(self):
        return next(i for i in automatic_overview(self.m, MON) if i["id"] == "schedules")["detail"]

    def test_the_name_for_the_log(self):
        name = self.m.schedule_name
        self.assertEqual(name({"time": "21:30", "action": "preset:Late night", "over": 30}), "21:30 over 30 min")
        self.assertEqual(name({"time": "21:30", "action": "preset:Late night"}), "21:30")
        self.assertEqual(name({"time": "sunset", "offset": -30, "action": "preset:Late night", "over": 15}), "sunset-30 over 15 min")
        self.assertEqual(name({"time": "07:00", "action": "wake:30", "then": "Focus"}), "07:00 (wake-up from 06:30) then Focus")
        self.assertEqual(name({"time": "07:00", "action": "wake:30"}), "07:00 (wake-up from 06:30)")

    def test_next_says_how_slowly(self):
        self.put({"time": "21:30", "days": EVERY, "action": "preset:Late night", "over": 30, "enabled": True})
        self.assertIn("Next: Late night over 30 minutes at 21:30.", self.text())

    def test_next_a_plain_preset_reads_as_before(self):
        self.put({"time": "21:30", "days": EVERY, "action": "preset:Late night", "enabled": True})
        self.assertIn("Next: Late night at 21:30.", self.text())

    def test_next_says_what_the_wake_up_ends_on(self):
        self.put({"time": "13:00", "days": EVERY, "action": "wake:30", "then": "Focus", "enabled": True})
        self.assertIn("Next: Wake-up, then Focus at 13:00.", self.text())

    def test_a_removed_preset_is_not_promised(self):
        self.put({"time": "13:00", "days": EVERY, "action": "wake:30", "then": "Old sunrise", "enabled": True})
        self.assertIn("Next: Wake-up at 13:00.", self.text())

    def test_the_wake_up_item_names_it_too(self):
        self.put({"time": "07:00", "days": EVERY, "action": "wake:30", "then": "Focus", "enabled": True})
        item = next(i for i in automatic_overview(self.m, MON) if i["id"] == "wake_up")
        self.assertIn("ready at 07:00, then Focus.", item["detail"])

    def test_skipping_says_it_with_the_words(self):
        self.put({"time": "21:30", "days": EVERY, "action": "preset:Late night", "over": 30, "enabled": True})
        self.m.skip_next_schedule(0, dict(self.config.data["schedules"][0]), MON)
        self.assertIn("Skipping Late night over 30 minutes at 21:30 today", self.text())


class TheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        read = lambda name: (UI / name).read_text("utf-8")
        cls.setup, cls.mock, cls.css = read("setup.js"), read("mock.js"), read("style.css")

    def test_a_preset_row_has_the_select_with_its_choices(self):
        self.assertIn('class: "sched-over", "aria-label": "How fast the preset arrives"', self.setup)
        for text in ('[0, "Now"]', '[5, "Over 5 minutes"]', '[15, "Over 15 minutes"]', '[30, "Over 30 minutes"]', '[60, "Over 60 minutes"]'):
            self.assertIn(text, self.setup)
        self.assertIn("isPreset(s)\n      ? h(\"select\", { class: \"sched-over\"", self.setup)

    def test_a_wake_up_row_has_the_then_select(self):
        self.assertIn('class: "sched-then", "aria-label": "Preset after the wake-up"', self.setup)
        self.assertIn('[["", "Nothing"]', self.setup)
        self.assertIn('"Then: " + p.name', self.setup)
        self.assertIn("(preset removed)", self.setup)

    def test_the_default_is_not_saved_and_a_changed_action_drops_what_does_not_fit(self):
        self.assertIn("if (+e.target.value) s.over = +e.target.value; else delete s.over;", self.setup)
        self.assertIn("if (e.target.value) s.then = e.target.value; else delete s.then;", self.setup)
        self.assertIn("if (!isPreset(s)) delete s.over;", self.setup)
        self.assertIn("if (!isWake(s)) delete s.then;", self.setup)

    def test_the_row_says_when_the_glide_starts_and_ends(self):
        self.assertIn("Starts changing at ${s.time}, and the lights show the preset at", self.setup)

    def test_the_row_wraps_cleanly(self):
        # (no wider than 15em, so a long "Then: … (preset removed)" doesn't squeeze what happens next to it)
        self.assertIn(".sched-over, .sched-then { flex: 0 1 auto; min-width: 0; max-width: min(100%, 15em); }", self.css)
        self.assertIn(".sched-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }", self.css)

    def test_the_sample_data_shows_both_and_a_removed_preset(self):
        self.assertIn('action: "preset:Late night", over: 30', self.mock)
        self.assertIn('action: "wake:30", then: "Focus"', self.mock)
        self.assertIn('then: "Old sunrise"', self.mock)
        self.assertIn("Wake-up", self.mock)
        self.assertIn("over ${x.over} minutes", self.mock)

    def test_the_server_keeps_the_calls_the_window_makes(self):
        api = (UI.parent / "api.py").read_text("utf-8")
        self.assertIn("def set_schedules(self, items):", api)
        self.assertIn("self._m.set_schedules(items)", api)


if __name__ == "__main__":
    unittest.main()
