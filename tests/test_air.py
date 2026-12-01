"""One light that shows poor air outside (airwatch.py). Nothing here touches the network (the air quality is a fake
that answers from a number) or the clock (the clocks are stand-ins), and no real device is used."""

import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import airwatch, signals
from glowstage.airwatch import EVERY, STALE, AirWatch, band, band_name, clean_from, parse, retry_after, shown_band
from glowstage.api import Api
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.netwatch import DIM, DIM_LEAST, NLM_IPV4_INTERNET, NetWatch
from glowstage.overview import automatic_overview
from glowstage.rainwatch import RainWatch
from glowstage.state import LightState
from tests import test_lock_keys as lk
from tests import test_rain as rain_tests

BASE = 1_800_000_300
UP, DOWN = NLM_IPV4_INTERNET, 0x10
GREEN, BLUE, ORANGE_RED, RED = "#00ff00", "#4682ff", "#ff2800", "#ff0000"
AMBER, ORANGE, VERY_POOR, MAGENTA = "#ffcd46", "#ff9600", "#ff1e14", "#aa0078"
FRIENDLY = {"moderate": AMBER, "poor": ORANGE, "very_poor": "#d55e00", "extreme": MAGENTA}


class Air:
    """Stands in for Open-Meteo's air quality: records every url and answers from a number (an Exception is raised)."""

    def __init__(self):
        self.urls, self.aqi, self.error, self.raw = [], 18, None, None

    def __call__(self, url):
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        if self.raw is not None:
            return self.raw
        return {"latitude": 52.36, "longitude": 4.9, "current": {"time": 1_800_000_000, "interval": 3600, "european_aqi": self.aqi}}


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now, self.wall = 1000.0, float(BASE)
        self.air = Air()
        self.aw = self.m.airwatch = AirWatch(self.m, fetch=self.air, place=lambda: (52.37, 4.89),
                                             clock=lambda: self.now, threaded=False)
        self.fc = rain_tests.Forecast(self)           # (the rain watch is told what the weather is; its clock is fixed)
        self.rw = self.m.rainwatch = RainWatch(self.m, fetch=self.fc, place=lambda: (52.37, 4.89),
                                               clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        self.flags = UP
        self.nw = self.m.netwatch = NetWatch(self.m, connectivity=lambda: self.flags, clock=lambda: self.now, threaded=False)
        self.lamp = lk.Keyboard("wled:1", "wled", 10)
        self.lamp.name = "Desk strip"
        self.m._register(self.lamp)
        self.sent = []
        self.m.workers[self.lamp.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 60})
        self.settings(air_watch=True, air_watch_light=self.lamp.id)

    def tearDown(self):
        for part in (self.aw, self.rw, self.nw):
            part.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def look(self, seconds=0.0):
        """Time passes, and everything that looks, looks."""
        self.now += seconds
        self.nw.poll()
        self.rw.poll()
        return self.aw.poll()

    def wait(self, seconds):
        """Time passes in looks of 5 seconds (what the threads do)."""
        for _ in range(int(seconds // 5)):
            self.look(5)

    def shown(self):
        return self.sent[-1].color if self.sent else None

    def poor(self, aqi=64):
        self.air.aqi = aqi


class Parsing(unittest.TestCase):
    def test_a_good_answer(self):
        self.assertEqual(parse({"current": {"european_aqi": 18}}), 18.0)
        self.assertEqual(parse({"current": {"european_aqi": 64.5, "time": 1}, "latitude": 52.0}), 64.5)
        self.assertEqual(parse({"current": {"european_aqi": 0}}), 0.0)

    def test_nothing_usable_is_none(self):
        for bad in (None, [], "poor", 5, {}, {"current": None}, {"current": {}}, {"current": []}, {"current": {"european_aqi": None}},
                    {"current": {"european_aqi": "64"}}, {"current": {"european_aqi": True}}, {"current": {"european_aqi": [64]}},
                    {"current": {"european_aqi": float("nan")}}, {"current": {"european_aqi": math.inf}},
                    {"current": {"european_aqi": -1}}, {"current": {"european_aqi": 1e9}}, {"european_aqi": 64},
                    {"error": True, "reason": "Out of range"}):
            self.assertIsNone(parse(bad), bad)

    def test_the_question_sends_only_the_rounded_place(self):
        link = airwatch.url(52.37, 4.89)
        self.assertEqual(link, "https://air-quality-api.open-meteo.com/v1/air-quality?latitude=52.37&longitude=4.89&current=european_aqi")
        self.assertEqual(link.count("="), 3)
        self.assertIn("latitude=52.09&longitude=5.12", airwatch.url(52.0907374, 5.1214201))


class TheBands(unittest.TestCase):
    def test_the_european_bands(self):
        for aqi, name in ((0, "good"), (19.9, "good"), (20, "fair"), (39, "fair"), (40, "moderate"), (59, "moderate"),
                          (60, "poor"), (79, "poor"), (80, "very poor"), (100, "very poor"), (100.5, "extremely poor"), (250, "extremely poor")):
            self.assertEqual(band_name(aqi), name, aqi)
        self.assertEqual([band(x) for x in (10, 30, 50, 70, 90, 120)], [0, 1, 2, 3, 4, 5])

    def test_the_chosen_band_is_the_threshold(self):
        moderate, poor, very_poor = (airwatch.FROM[k] for k in ("moderate", "poor", "very_poor"))
        self.assertEqual([shown_band(x, moderate) for x in (30, 40, 59, 60, 90, 120)], [0, 2, 2, 3, 4, 5])
        self.assertEqual([shown_band(x, poor) for x in (30, 40, 59, 60, 90, 120)], [0, 0, 0, 3, 4, 5])
        self.assertEqual([shown_band(x, very_poor) for x in (30, 59, 60, 79, 80, 100, 101)], [0, 0, 0, 0, 4, 4, 5])

    def test_the_setting_is_one_of_three(self):
        for good in ("moderate", "poor", "very_poor"):
            self.assertEqual(clean_from(good), good)
        for bad in (None, "", "extreme", "Poor", 3, ["poor"], {}):
            self.assertEqual(clean_from(bad), "poor", bad)


class Asking(Setup):
    def test_it_asks_when_it_starts_and_then_every_thirty_minutes(self):
        self.assertEqual(EVERY, 1800)
        self.look()
        self.assertEqual(len(self.air.urls), 1)
        self.wait(1795)
        self.assertEqual(len(self.air.urls), 1)
        self.look(5)                                        # 1800 seconds after the first question
        self.assertEqual(len(self.air.urls), 2)
        self.wait(1795)
        self.assertEqual(len(self.air.urls), 2)
        self.look(5)
        self.assertEqual(len(self.air.urls), 3)

    def test_it_never_asks_while_it_is_off(self):
        self.settings(air_watch=False)
        self.wait(3600)
        self.assertEqual(self.air.urls, [])

    def test_it_never_asks_without_a_light(self):
        self.settings(air_watch_light="")
        self.wait(3600)
        self.settings(air_watch_light="nothing:here")
        self.wait(3600)
        self.assertEqual(self.air.urls, [])

    def test_it_stops_asking_when_it_is_switched_off_and_asks_again_when_it_is_back_on(self):
        self.look()
        self.settings(air_watch=False)
        self.aw.changed()
        self.wait(3600)
        self.assertEqual(len(self.air.urls), 1)
        self.settings(air_watch=True)
        self.aw.changed()
        self.look(5)
        self.assertEqual(len(self.air.urls), 2)

    def test_it_asks_for_the_european_index_at_the_rounded_place(self):
        self.look()
        link = self.air.urls[0]
        self.assertTrue(link.startswith("https://air-quality-api.open-meteo.com/v1/air-quality?"))
        for part in ("latitude=52.37", "longitude=4.89", "current=european_aqi"):
            self.assertIn(part, link)
        self.assertEqual(link.count("="), 3)

    def test_the_place_is_the_weather_looks_place_and_rounded(self):
        aw = AirWatch(self.m, fetch=self.air, clock=lambda: self.now, threaded=False)
        self.settings(weather_place={"name": "Utrecht", "lat": 52.0907374, "lon": 5.1214201})
        try:
            aw.poll()
            self.assertIn("latitude=52.09&longitude=5.12", self.air.urls[-1])
            self.settings(weather_place={})                 # (the middle of the country: the same code as the look)
            aw.poll(self.now + 1)
            lat, lon = self.m.engine.weather.place()[1:3]
            self.assertIn(f"latitude={lat:.2f}&longitude={lon:.2f}", self.air.urls[-1])
            self.assertEqual(len(self.air.urls), 2)         # (another place: asked at once)
        finally:
            aw.stop()

    def test_it_uses_the_fetch_function_of_the_weather_look_by_default(self):
        links = []
        self.m.engine.weather._fetch = lambda link: links.append(link) or self.air(link)
        aw = AirWatch(self.m, clock=lambda: self.now, threaded=False)
        try:
            aw.poll()
            self.assertEqual(len(links), 1)
            self.assertIn("current=european_aqi", links[0])
        finally:
            aw.stop()


class Failing(Setup):
    def test_a_failed_question_keeps_the_last_answer_for_an_hour(self):
        self.poor()
        self.look()
        self.assertEqual(self.aw.state, "show")
        self.air.error = OSError("no network")
        self.wait(1800)
        self.assertEqual(self.aw.state, "show")
        self.assertEqual(self.aw.painted, self.lamp.id)
        self.wait(1700)                                     # (3500 seconds after the answer: still trusted)
        self.assertEqual(self.aw.painted, self.lamp.id)

    def test_after_an_hour_the_light_goes_back_and_it_says_it_cant_tell(self):
        self.poor()
        self.look()
        self.air.error = OSError("no network")
        self.wait(STALE + 10)
        self.assertEqual(self.aw.state, "unknown")
        self.assertIsNone(self.aw.painted)
        self.assertEqual(self.shown(), GREEN)
        self.assertEqual(self.aw.describe()["text"], "Can't tell right now")

    def test_nothing_is_shown_when_the_first_question_fails_and_nothing_is_raised(self):
        self.air.error = TimeoutError("slow")
        self.look()
        self.assertEqual(self.aw.state, "unknown")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.aw.describe()["text"], "Can't tell right now")

    def test_an_answer_that_says_nothing_counts_as_a_failure(self):
        for raw in ({"hello": "world"}, {"current": {"european_aqi": None}}, "<html>", [], {"current": {"european_aqi": "bad"}}):
            self.air.raw = raw
            self.look(EVERY)
            self.assertEqual(self.aw.state, "unknown", raw)
            self.assertEqual(self.sent, [], raw)
        self.assertGreaterEqual(self.aw._fails, 1)

    def test_it_backs_off_after_repeated_failures(self):
        self.assertEqual([retry_after(n) for n in range(1, 7)], [1800, 3600, 7200, 7200, 7200, 7200])
        self.air.error = OSError("down")
        self.look()
        self.wait(1795)
        self.assertEqual(len(self.air.urls), 1)
        self.look(5)                                        # (30 minutes after the first)
        self.assertEqual(len(self.air.urls), 2)
        self.wait(3595)
        self.assertEqual(len(self.air.urls), 2)             # (the second wait is an hour)
        self.look(5)
        self.assertEqual(len(self.air.urls), 3)

    def test_a_good_answer_brings_back_the_thirty_minutes_and_the_light_comes_back_by_itself(self):
        self.poor()
        self.air.error = OSError("down")
        self.wait(STALE + 1800)
        self.assertEqual(self.aw.state, "unknown")
        self.air.error = None
        self.wait(3600)
        self.assertEqual((self.aw._fails, self.aw.state), (0, "show"))
        self.assertEqual(self.aw.painted, self.lamp.id)
        asked = len(self.air.urls)
        self.wait(1800)
        self.assertEqual(len(self.air.urls), asked + 1)


class TheColor(Setup):
    def tinted(self, aqi):
        self.poor(aqi)
        self.look()
        return self.sent[-1]

    def test_each_band_has_a_soft_steady_color_of_its_own(self):
        self.settings(air_watch_from="moderate")
        for aqi, color in ((45, AMBER), (64, ORANGE), (85, VERY_POOR), (130, MAGENTA)):
            st = self.tinted_again(aqi)
            self.assertEqual((st.color, st.mode, st.on, st.pulse, st.brightness), (color, "color", True, 0, DIM), aqi)

    def tinted_again(self, aqi):
        self.air.aqi = aqi
        self.look(EVERY)
        return self.sent[-1]

    def test_the_colors_are_the_air_signals_and_differ_with_the_color_blind_setting(self):
        names = ("air_moderate", "air_poor", "air_very_poor", "air_extreme")
        usual = [signals.pick(n, False) for n in names]
        friendly = [signals.pick(n, True) for n in names]
        self.assertEqual(len(set(usual)), 4)
        self.assertEqual(len(set(friendly)), 4)
        self.assertEqual([u == f for u, f in zip(usual, friendly)], [True, True, False, True])   # (only the red one changes)
        self.assertEqual([signals.hex_color(n, {"colorblind_signals": True}) for n in names], list(FRIENDLY.values()))
        self.settings(colorblind_signals=True)
        self.assertEqual(self.tinted(85).color, FRIENDLY["very_poor"])

    def test_the_color_blind_setting_changing_recolors_the_light_at_once(self):
        self.poor(85)
        self.look()
        self.assertEqual(self.shown(), VERY_POOR)
        self.settings(colorblind_signals=True)
        self.aw.changed()
        self.assertEqual(self.shown(), FRIENDLY["very_poor"])
        self.assertEqual(self.aw.painted, self.lamp.id)

    def test_a_worse_or_better_band_moves_the_color_without_giving_the_light_back(self):
        self.settings(air_watch_from="moderate")
        self.poor(45)
        self.look()
        self.sent.clear()
        self.air.aqi = 85
        self.look(EVERY)
        self.assertEqual([s.color for s in self.sent], [VERY_POOR])
        self.air.aqi = 65
        self.look(EVERY)
        self.assertEqual([s.color for s in self.sent], [VERY_POOR, ORANGE])
        self.assertEqual(self.m.change_log()[0]["what"], "Poor air outside: showing it on Desk strip")
        self.assertEqual(len(self.m.change_log()), 1)       # (still one story: it never let go)

    def test_never_brighter_than_the_light_itself(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 20})
        self.assertEqual(self.tinted(64).brightness, 20)

    def test_never_above_thirty_percent(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 100})
        self.assertEqual(self.tinted(64).brightness, 30)

    def test_a_very_dim_light_still_shows_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 3})
        self.assertEqual(self.tinted(64).brightness, DIM_LEAST)

    def test_an_effect_light_shows_a_plain_color_without_a_pulse(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow", "pulse": 40})
        st = self.tinted(64)
        self.assertEqual((st.mode, st.color, st.pulse), ("color", ORANGE, 0))

    def test_the_saved_state_is_never_changed(self):
        self.tinted(64)
        self.assertEqual(self.m.states[self.lamp.id].color, GREEN)
        self.assertEqual(self.m.states[self.lamp.id].brightness, 60)
        self.assertEqual([i for i, s in self.m.config["states"].items() if s.get("color") == ORANGE], [])


class TheThreshold(Setup):
    def test_below_the_chosen_band_the_light_is_left_alone(self):
        for choice, aqi in (("moderate", 39), ("poor", 59), ("very_poor", 79)):
            self.settings(air_watch_from=choice)
            self.poor(aqi)
            self.look(EVERY)
            self.assertEqual((self.aw.state, self.sent, self.aw.painted), ("clear", [], None), choice)

    def test_at_the_chosen_band_it_shows(self):
        for choice, aqi, color in (("moderate", 40, AMBER), ("poor", 60, ORANGE), ("very_poor", 80, VERY_POOR)):
            self.settings(air_watch_from=choice)
            self.poor(aqi)
            self.look(EVERY)
            self.assertEqual(self.shown(), color, choice)
            self.assertEqual(self.aw.painted, self.lamp.id)
            self.poor(10)
            self.look(EVERY)
            self.assertIsNone(self.aw.painted)

    def test_a_good_or_fair_day_shows_nothing_even_from_moderate(self):
        self.settings(air_watch_from="moderate")
        for aqi in (0, 18, 25, 39.9):
            self.poor(aqi)
            self.look(EVERY)
            self.assertEqual(self.sent, [], aqi)

    def test_changing_the_band_moves_the_light_at_once_without_a_question(self):
        self.poor(45)
        self.look()
        self.assertEqual(self.sent, [])
        asked = len(self.air.urls)
        self.settings(air_watch_from="moderate")
        self.aw.changed()
        self.assertEqual(self.shown(), AMBER)
        self.settings(air_watch_from="very_poor")
        self.aw.changed()
        self.assertEqual(self.shown(), GREEN)
        self.assertIsNone(self.aw.painted)
        self.assertEqual(len(self.air.urls), asked)

    def test_a_setting_that_makes_no_sense_means_poor(self):
        self.settings(air_watch_from="nonsense")
        self.assertEqual(self.aw.threshold(), airwatch.FROM["poor"])


class HoldingAndGivingBack(Setup):
    def test_nothing_changes_while_the_air_is_good(self):
        self.wait(3600)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.aw.painted)
        self.assertEqual(self.aw.state, "clear")

    def test_the_light_takes_the_color_when_the_air_is_poor_and_comes_back_when_it_is_better(self):
        self.poor()
        self.look()
        self.assertEqual(self.aw.painted, self.lamp.id)
        self.poor(30)
        self.wait(EVERY)
        self.assertIsNone(self.aw.painted)
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])
        self.assertEqual(self.sent[-1].color, GREEN)

    def test_switching_it_off_gives_the_light_back(self):
        self.poor()
        self.look()
        self.settings(air_watch=False)
        self.aw.changed()
        self.assertEqual(self.sent[-1].color, GREEN)
        self.assertIsNone(self.aw.painted)
        self.assertEqual((self.aw.state, self.aw.describe()["text"]), ("off", ""))

    def test_choosing_no_light_gives_it_back(self):
        self.poor()
        self.look()
        self.settings(air_watch_light="")
        self.aw.changed()
        self.assertEqual(self.sent[-1].color, GREEN)
        self.assertIsNone(self.aw.painted)

    def test_choosing_another_light_moves_it_at_once_without_a_question(self):
        other = lk.Keyboard("wled:2", "wled", 10)
        self.m._register(other)
        self.m.workers[other.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[other.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
        self.poor()
        self.look()
        asked = len(self.air.urls)
        self.settings(air_watch_light=other.id)
        self.aw.changed()
        self.assertEqual([s.color for s in self.sent[-2:]], [GREEN, ORANGE])
        self.assertEqual(self.aw.painted, other.id)
        self.assertEqual(len(self.air.urls), asked)

    def test_the_app_ending_gives_the_light_back(self):
        self.poor()
        self.look()
        self.aw.stop()
        self.assertEqual(self.sent[-1].color, GREEN)
        self.assertIsNone(self.aw.painted)
        self.look(5)
        self.assertEqual(self.aw.state, "off")

    def test_a_light_that_is_removed_is_not_used_and_gives_nothing_to_send(self):
        self.poor()
        self.look()
        self.assertEqual(self.aw.painted, self.lamp.id)
        self.settings(air_watch_light="nothing:here")
        self.assertEqual((self.aw.light_id(), self.aw.wanted()), ("", False))
        self.assertEqual(self.look(5), "off")
        self.assertIsNone(self.aw.painted)

    def test_a_light_that_is_off_stays_off(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": GREEN})
        self.poor()
        self.wait(120)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.aw.painted)

    def test_a_light_that_is_switched_on_meanwhile_gets_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": GREEN})
        self.poor()
        self.wait(60)
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 50})
        self.look(5)
        self.assertEqual(self.shown(), ORANGE)

    def test_a_locked_light_is_left_alone(self):
        self.m.config.data["locked"] = [self.lamp.id]
        self.poor()
        self.wait(120)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.aw.painted)

    def test_a_light_that_is_off_line_waits(self):
        self.lamp.online = False
        self.poor()
        self.wait(60)
        self.assertEqual(self.sent, [])
        self.lamp.online = True
        self.look(5)
        self.assertEqual(self.shown(), ORANGE)

    def test_an_effect_doesnt_draw_over_it(self):
        self.lamp.streaming = True
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.poor()
        self.look()
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.poor(10)
        self.wait(EVERY)
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])

    def test_a_program_pulse_does_not_go_over_it(self):
        self.poor()
        self.look()
        self.assertEqual(self.m.attention._takeable([self.lamp.id]), [])
        self.poor(10)
        self.wait(EVERY)
        self.assertEqual(self.m.attention._takeable([self.lamp.id]), [self.lamp.id])

    def test_the_night_limit_and_key_overlays_resend_the_color_not_the_look(self):
        self.poor()
        self.look()
        real = self.m.states[self.lamp.id]
        shown = self.m.micmute.effective(self.lamp.id, real)
        self.assertEqual((shown.color, shown.brightness), (ORANGE, DIM))
        self.assertIs(self.m.micmute.effective("other:light", real), real)
        self.poor(10)
        self.wait(EVERY)
        self.assertIs(self.m.micmute.effective(self.lamp.id, real), real)

    def test_a_light_that_comes_back_online_has_the_color_again(self):
        self.poor()
        self.look()
        self.sent.clear()
        self.aw.repaint(self.lamp.id)
        self.assertEqual([s.color for s in self.sent], [ORANGE])
        self.aw.repaint("other:light")
        self.assertEqual(len(self.sent), 1)

    def test_a_balance_window_keeps_its_white(self):
        self.m._white[self.lamp.id] = LightState.from_dict({"on": True, "color": "#ffffff"})
        self.poor()
        self.look()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.aw.painted, self.lamp.id)

    def test_the_idle_dim_and_the_battery_leave_the_light_alone(self):
        self.poor()
        self.look()
        self.assertIn(self.lamp.id, self.m.battery._exempt_ids())
        self.assertTrue(self.m.idledim._covered(self.lamp.id))


class ChangedMeanwhile(Setup):
    def setUp(self):
        super().setUp()
        self.poor()
        self.look()

    def test_a_change_by_hand_shows_and_is_not_painted_over(self):
        mine = self.m.states[self.lamp.id]
        self.m.states[self.lamp.id] = mine.patched({"color": "#0000ff"})
        self.look(5)
        self.assertIsNone(self.aw.painted)
        self.assertEqual(len(self.sent), 1)
        self.look(300)
        self.assertEqual(len(self.sent), 1)
        self.assertIs(self.m.micmute.effective(self.lamp.id, self.m.states[self.lamp.id]), self.m.states[self.lamp.id])

    def test_the_next_poor_air_shows_again_after_a_better_spell(self):
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"color": "#0000ff"})
        self.look(5)
        self.poor(10)
        self.wait(EVERY)
        self.assertEqual(self.aw.state, "clear")
        self.poor()
        self.wait(EVERY)
        self.assertEqual(self.sent[-1].color, ORANGE)
        self.assertEqual(self.aw.painted, self.lamp.id)

    def test_switching_the_light_off_meanwhile_keeps_it_off(self):
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"on": False})
        self.wait(300)
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.aw.painted)

    def test_the_light_show_starting_keeps_the_color_on_top(self):
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"mode": "effect", "effect": "music_show"})
        self.look(5)
        self.assertEqual(self.aw.painted, self.lamp.id)
        self.assertEqual(self.sent[-1].color, ORANGE)
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.poor(10)
        self.wait(EVERY)
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])


class WithTheOtherOverlays(Setup):
    """Rain on the way, no internet and the muted microphone can want the light the air is on. The mute is in front,
    then no internet, then rain, then the air: the one in front keeps the light, the air waits behind it, and when
    the last one leaves the light has its own look back."""

    def setUp(self):
        super().setUp()
        self.settings(rain_watch=True, rain_watch_light=self.lamp.id, net_watch=True, net_watch_light=self.lamp.id, mic_mute_light=self.lamp.id)

    def rain(self, on=True):
        self.fc.current = 0.8 if on else 0.0
        self.wait(600)

    def test_rain_wins_on_the_same_light_and_the_air_waits_behind_it(self):
        self.poor()
        self.look()
        self.assertEqual(self.shown(), ORANGE)
        self.rain()
        self.assertEqual(self.shown(), BLUE)
        self.assertEqual((self.rw.painted, self.aw.painted), (self.lamp.id, self.lamp.id))
        self.sent.clear()
        self.wait(EVERY)
        self.assertEqual(self.sent, [])                      # (the air sends nothing while rain is in front)

    def test_when_the_rain_is_over_the_light_goes_to_the_air_not_to_its_own_look(self):
        self.poor()
        self.rain()
        self.assertEqual(self.shown(), BLUE)
        self.sent.clear()
        self.rain(False)
        self.assertEqual([s.color for s in self.sent], [ORANGE])
        self.poor(10)
        self.wait(EVERY)
        self.assertEqual(self.shown(), GREEN)

    def test_the_air_starting_while_rain_is_on_does_not_cover_it(self):
        self.rain()
        self.assertEqual(self.shown(), BLUE)
        self.poor()
        self.wait(EVERY)
        self.assertEqual(self.shown(), BLUE)
        self.assertEqual(self.aw.painted, self.lamp.id)
        self.assertEqual(self.m.micmute.effective(self.lamp.id, self.m.states[self.lamp.id]).color, BLUE)

    def test_the_effective_chain_goes_mute_net_rain_air(self):
        real = self.m.states[self.lamp.id]
        self.poor()
        self.look()
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, ORANGE)
        self.rain()
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, BLUE)
        self.flags = DOWN
        self.wait(30)
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, ORANGE_RED)
        self.m.micmute._show(True)
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, RED)

    def test_the_air_waits_behind_no_internet_and_comes_back_when_it_is_back(self):
        self.poor()
        self.flags = DOWN
        self.wait(30)
        self.assertEqual(self.shown(), ORANGE_RED)
        self.assertEqual(self.aw.painted, self.lamp.id)
        self.sent.clear()
        self.flags = UP
        self.wait(10)
        self.assertEqual([s.color for s in self.sent], [ORANGE])

    def test_the_air_waits_behind_the_mute(self):
        self.m.micmute._show(True)
        self.poor()
        self.look()
        self.assertEqual(self.shown(), RED)
        self.m.micmute._show(False)
        self.wait(10)
        self.assertEqual(self.shown(), ORANGE)

    def test_nothing_between_shows_the_lights_own_look(self):
        for first, second in (("air", "rain"), ("rain", "air")):
            self.sent.clear()
            for which in (first, second):
                if which == "rain":
                    self.rain()
                else:
                    self.poor()
                    self.wait(10)
            self.assertNotIn(GREEN, [s.color for s in self.sent], (first, second))
            for which in (first, second):
                if which == "rain":
                    self.rain(False)
                else:
                    self.poor(10)
                    self.wait(EVERY)
            self.assertEqual(self.shown(), GREEN, (first, second))
            self.assertEqual({self.aw.painted, self.rw.painted}, {None})

    def test_the_end_of_the_app_does_not_wipe_the_others(self):
        self.poor()
        self.rain()
        self.aw.stop()
        self.assertEqual(self.shown(), BLUE)
        self.rw.stop()
        self.assertEqual(self.shown(), GREEN)


class TheHistory(Setup):
    def words(self):
        return [(c["what"], c["by"], c.get("kind")) for c in self.m.change_log()]

    def test_the_start_and_the_end_are_told_as_signals_once(self):
        self.poor()
        self.look()
        self.wait(600)
        self.assertEqual(self.words(), [("Poor air outside: showing it on Desk strip", "Air watch", "signal")])
        self.poor(80)                                        # (it gets worse: still the same one)
        self.wait(EVERY)
        self.assertEqual(len(self.words()), 1)
        self.poor(10)
        self.wait(EVERY)
        self.assertEqual(self.words()[0], ("The air outside is better", "Air watch", "signal"))
        self.assertEqual(self.m.change_log()[0]["lights"], ["Desk strip"])

    def test_no_light_to_show_it_means_no_entry(self):
        self.m.set_power_all(False)
        self.m._changes.clear()
        self.poor()
        self.wait(EVERY)
        self.poor(10)
        self.wait(EVERY)
        self.assertEqual(self.m.change_log(), [])

    def test_good_air_tells_nothing(self):
        self.wait(3600)
        self.assertEqual(self.m.change_log(), [])

    def test_losing_the_answer_gives_the_light_back_without_saying_the_air_is_better(self):
        self.poor()
        self.look()
        self.air.error = OSError("down")
        self.wait(STALE + 10)
        self.assertEqual([w for w, _, _ in self.words()], ["Poor air outside: showing it on Desk strip"])


class WhatTheWindowSees(Setup):
    def test_the_lines(self):
        self.assertEqual(self.aw.describe()["text"], "")                 # (not asked yet)
        self.aw.changed()
        self.assertEqual(self.aw.describe()["text"], "")
        self.look()
        self.assertEqual(self.aw.describe()["text"], "Air is good (AQI 18)")
        self.poor(45)
        self.wait(EVERY)
        self.assertEqual(self.aw.describe()["text"], "Air is moderate (AQI 45)")
        self.poor(64)
        self.wait(EVERY)
        self.assertEqual(self.aw.describe()["text"], "Air is poor (AQI 64): Desk strip is orange")
        self.assertTrue(self.aw.describe()["shown"])
        self.poor(85)
        self.wait(EVERY)
        self.assertEqual(self.aw.describe()["text"], "Air is very poor (AQI 85): Desk strip is red")
        self.poor(140)
        self.wait(EVERY)
        self.assertEqual(self.aw.describe()["text"], "Air is extremely poor (AQI 140): Desk strip is magenta")
        self.air.error = OSError("down")
        self.wait(STALE + 10)
        self.assertEqual(self.aw.describe()["text"], "Can't tell right now")

    def test_the_words_when_the_light_cant_show_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": GREEN})
        self.poor()
        self.look()
        d = self.aw.describe()
        self.assertEqual((d["text"], d["shown"]), ("Air is poor (AQI 64)", False))

    def test_nothing_to_say_while_it_is_off(self):
        self.settings(air_watch=False)
        d = self.aw.describe()
        self.assertEqual((d["on"], d["state"], d["text"], d["shown"], d["from"]), (False, "off", "", False, "poor"))
        self.assertEqual(self.aw.summary(), "off")

    def test_the_report_names_it(self):
        self.look()
        self.assertIn(self.lamp.id, self.aw.summary())
        self.assertIn("clear", self.aw.summary())
        self.settings(air_watch_light="")
        self.assertEqual(self.aw.summary(), "on (no light chosen)")

    def test_the_overview_says_it_when_on_and_not_when_off(self):
        got = [i for i in automatic_overview(self.m) if i["id"] == "air_watch"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "Poor air outside")
        self.assertEqual(got[0]["go"], "air-watch")
        self.settings(air_watch=False)
        self.assertEqual([i for i in automatic_overview(self.m) if i["id"] == "air_watch"], [])


class Settings(Setup):
    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Config(Path(tmp) / "config.json")["settings"]
            self.assertEqual((s["air_watch"], s["air_watch_light"], s["air_watch_from"]), (False, "", "poor"))

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        s = self.m.config["settings"]
        self.assertTrue(api.set_setting("air_watch", False)["ok"])
        self.assertIs(s["air_watch"], False)
        self.assertFalse(api.set_setting("air_watch", "abc")["ok"])
        self.assertFalse(api.set_setting("air_watch", 5)["ok"])
        self.assertTrue(api.set_setting("air_watch_light", self.lamp.id)["ok"])
        self.assertFalse(api.set_setting("air_watch_light", "nothing:here")["ok"])
        self.assertFalse(api.set_setting("air_watch_light", "x" * 5000)["ok"])
        self.assertEqual(s["air_watch_light"], self.lamp.id)
        self.assertTrue(api.set_setting("air_watch_light", "")["ok"])
        self.assertEqual(s["air_watch_light"], "")
        for good in ("moderate", "poor", "very_poor"):
            self.assertTrue(api.set_setting("air_watch_from", good)["ok"], good)
            self.assertEqual(s["air_watch_from"], good)
        for bad in ("extreme", "", None, 3, ["poor"]):
            self.assertFalse(api.set_setting("air_watch_from", bad)["ok"], bad)
        self.assertEqual(s["air_watch_from"], "very_poor")

    def test_switching_it_on_through_the_api_shows_later_not_now(self):
        self.settings(air_watch=False)
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertTrue(api.set_setting("air_watch", True)["ok"])
        self.assertEqual(self.aw.state, "checking")
        self.assertEqual((self.sent, self.air.urls), ([], []))           # (the question comes from the thread, not from the switch)

    def test_the_window_gets_it_with_everything_else(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertEqual(api._m.airwatch.describe()["light"], self.lamp.id)

    def test_the_manager_has_one_and_stops_it(self):
        real = DeviceManager(Config(Path(self.tmp.name) / "other.json"))
        self.assertIsInstance(real.airwatch, AirWatch)
        real.airwatch.stop()
        real._stop.set()


class TheThread(Setup):
    def test_the_thread_only_runs_while_it_is_wanted(self):
        aw = AirWatch(self.m, fetch=self.air, place=lambda: (52.37, 4.89), clock=lambda: self.now)
        try:
            self.settings(air_watch=False)
            aw.sync()
            self.assertFalse(aw.running())
            self.settings(air_watch=True)
            aw.sync()
            self.assertTrue(aw.running())
        finally:
            aw.stop()
            if aw._thread is not None:
                aw._thread.join(5)
        self.assertFalse(aw.running())


if __name__ == "__main__":
    unittest.main()
