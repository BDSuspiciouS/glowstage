"""One light that shows rain is on the way (rainwatch.py). Nothing here touches the network (the forecast is a fake
that answers from a list of numbers) or the clock (the clocks are stand-ins), and no real device is used."""

import datetime
import itertools
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import rainwatch, signals
from glowstage.api import Api
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.netwatch import DIM, DIM_LEAST, NLM_IPV4_INTERNET, NetWatch
from glowstage.overview import automatic_overview
from glowstage.quiet import QuietHours
from glowstage.rainwatch import EVERY, STALE, RainWatch, judge, parse, retry_after
from glowstage.state import LightState
from tests import test_lock_keys as lk

BASE = 1_800_000_300            # wall clock at the start: 5 minutes into a quarter hour (1_800_000_000 is on one)
W0 = 1_800_000_000
UP, DOWN = NLM_IPV4_INTERNET, 0x10
GREEN, BLUE, ORANGE_RED, RED = "#00ff00", "#4682ff", "#ff2800", "#ff0000"


class Forecast:
    """Stands in for Open-Meteo: records every url and answers from numbers (an Exception is raised).
    steps[0] is the quarter hour that has just ended, steps[1] the one that is on now, steps[2] the one that
    starts in 10 minutes, steps[3] the one in 25 minutes, steps[4] the one in 40 minutes (outside the window)."""

    def __init__(self, test):
        self.t, self.urls = test, []
        self.steps, self.current, self.error, self.raw = [0.0] * 8, 0.0, None, None

    def __call__(self, url):
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        if self.raw is not None:
            return self.raw
        w0 = int(self.t.wall // 900 * 900)
        return {"utc_offset_seconds": 3600, "current": {"time": w0, "interval": 900, "precipitation": self.current},
                "minutely_15": {"time": [w0 + 900 * k for k in range(8)], "precipitation": list(self.steps)}}


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.now, self.wall = 1000.0, float(BASE)
        self.fc = Forecast(self)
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
        self.settings(rain_watch=True, rain_watch_light=self.lamp.id)

    def tearDown(self):
        self.rw.stop()
        self.nw.stop()
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def look(self, seconds=0.0):
        """Time passes, and everything that looks, looks."""
        self.now += seconds
        self.wall += seconds
        self.nw.poll()
        return self.rw.poll()

    def wait(self, seconds):
        """Time passes in looks of 5 seconds (what the threads do)."""
        for _ in range(int(seconds // 5)):
            self.look(5)

    def rain_all_the_time(self):
        self.fc.steps = [0] + [0.5] * 7

    def rain_in_ten_minutes(self):
        self.fc.steps = [0, 0, 0.5, 0, 0, 0, 0, 0]

    def shown(self):
        return self.sent[-1].color if self.sent else None


class Parsing(unittest.TestCase):
    def good(self, **kw):
        return {**{"current": {"precipitation": 0.0}, "minutely_15": {"time": [W0 + 900, W0 + 1800], "precipitation": [0.0, 0.3]},
                   "utc_offset_seconds": 7200}, **kw}

    def test_a_good_answer(self):
        got = parse(self.good())
        self.assertEqual(got, {"current": 0.0, "steps": [(W0 + 900, 0.0), (W0 + 1800, 0.3)], "offset": 7200})

    def test_nothing_usable_is_none(self):
        for bad in (None, [], "rain", 5, {}, {"current": None}, {"current": {}}, {"minutely_15": {}},
                    {"current": {"precipitation": None}, "minutely_15": {"time": [], "precipitation": []}},
                    {"current": {"precipitation": float("nan")}}, {"current": {"precipitation": "heavy"}},
                    {"current": {"precipitation": True}}, {"current": {"precipitation": -1}},
                    {"minutely_15": {"time": [W0], "precipitation": [float("nan")]}}):
            self.assertIsNone(parse(bad), bad)

    def test_odd_steps_are_left_out_and_the_rest_kept(self):
        raw = self.good(minutely_15={"time": [W0 + 900, "x", None, W0 + 2700, True, float("inf"), W0 + 3600, W0 + 4500],
                                     "precipitation": [0.2, 0.2, 0.2, None, 0.2, 0.2, float("nan"), -0.5]})
        self.assertEqual(parse(raw)["steps"], [(W0 + 900, 0.2)])

    def test_lists_of_different_lengths_use_what_pairs_up(self):
        raw = self.good(minutely_15={"time": [W0 + 900, W0 + 1800, W0 + 2700], "precipitation": [0.2]})
        self.assertEqual(parse(raw)["steps"], [(W0 + 900, 0.2)])
        raw = self.good(minutely_15={"time": "soon", "precipitation": 0.4})
        self.assertEqual(parse(raw)["steps"], [])

    def test_only_the_current_rain_is_enough_to_say_it_rains(self):
        got = parse({"current": {"precipitation": 0.4}})
        self.assertEqual((got["current"], got["steps"]), (0.4, []))

    def test_an_offset_that_makes_no_sense_is_dropped(self):
        for bad in ("1", None, 99 * 3600, True, 3.5):
            self.assertIsNone(parse(self.good(utc_offset_seconds=bad))["offset"], bad)
        self.assertEqual(parse(self.good(utc_offset_seconds=-18000))["offset"], -18000)

    def test_absurd_amounts_are_not_trusted(self):
        self.assertIsNone(parse({"current": {"precipitation": 1e9}}))
        self.assertIsNone(parse({"current": {"precipitation": math.inf}}))


class TheWindow(unittest.TestCase):
    def judge(self, steps, current=0.0, ago=0.0):
        data = {"current": current, "offset": 3600,
                "steps": [(W0 + 900 * k, mm) for k, mm in enumerate(steps)]}
        return judge(data, BASE, BASE - ago)

    def test_dry(self):
        self.assertEqual(self.judge([0, 0, 0, 0, 0, 0, 0, 0]), ("dry", None))

    def test_the_threshold_is_a_tenth_of_a_millimeter(self):
        self.assertEqual(self.judge([0, 0, 0.09, 0, 0, 0, 0, 0])[0], "dry")
        self.assertEqual(self.judge([0, 0, 0.1, 0, 0, 0, 0, 0])[0], "soon")
        self.assertEqual(self.judge([0, 0, 0, 0, 0, 0, 0, 0], current=0.09)[0], "dry")
        self.assertEqual(self.judge([0, 0, 0, 0, 0, 0, 0, 0], current=0.1)[0], "now")

    def test_rain_that_starts_inside_the_next_30_minutes_counts(self):
        got = self.judge([0, 0, 0.5, 0, 0, 0, 0, 0])             # (starts in 10 minutes)
        self.assertEqual(got, ("soon", W0 + 900))
        got = self.judge([0, 0, 0, 0.5, 0, 0, 0, 0])             # (starts in 25 minutes)
        self.assertEqual(got, ("soon", W0 + 1800))

    def test_rain_that_starts_later_than_30_minutes_does_not(self):
        self.assertEqual(self.judge([0, 0, 0, 0, 2.0, 2.0, 2.0, 2.0]), ("dry", None))     # (the quarter hour that starts in 40 minutes)

    def test_the_quarter_hour_that_is_on_now_is_rain_now(self):
        self.assertEqual(self.judge([0, 0.4, 0, 0, 0, 0, 0, 0])[0], "now")

    def test_a_quarter_hour_that_is_over_is_no_rain(self):
        self.assertEqual(self.judge([5.0, 0, 0, 0, 0, 0, 0, 0]), ("dry", None))

    def test_raining_now_from_the_current_value_only_while_it_is_fresh(self):
        self.assertEqual(self.judge([0] * 8, current=1.0, ago=300)[0], "now")
        self.assertEqual(self.judge([0] * 8, current=1.0, ago=1200)[0], "dry")

    def test_the_earliest_rain_is_the_one_told(self):
        self.assertEqual(self.judge([0, 0, 0, 0.5, 0.5, 0, 0, 0]), ("soon", W0 + 1800))
        self.assertEqual(self.judge([0, 0, 0.5, 0.5, 0, 0, 0, 0]), ("soon", W0 + 900))

    def test_an_answer_that_says_nothing_about_the_next_half_hour_is_unknown(self):
        self.assertEqual(self.judge([0, 0]), ("dry", None))       # (the step that is on now is in it)
        self.assertEqual(self.judge([0]), ("unknown", None))
        self.assertEqual(judge({"current": 0.0, "offset": None, "steps": []}, BASE, BASE), ("unknown", None))

    def test_a_pc_clock_that_is_far_off_cannot_place_the_steps(self):
        steps = [(W0 + 900 * k, 0.5 if k == 5 else 0.0) for k in range(8)]       # (rain in the quarter hour that ends 75 minutes after W0)
        data = {"current": 0.0, "offset": 3600, "at": float(W0), "steps": steps}
        self.assertEqual(judge(data, BASE, BASE)[0], "dry")                      # (a right clock: it is far off)
        self.assertEqual(judge(data, BASE + 3600, BASE + 3600), ("unknown", None))     # (an hour ahead: it would say "rain soon")
        self.assertEqual(judge(data, BASE - 3600, BASE - 3600), ("unknown", None))     # (an hour behind)
        self.assertEqual(judge(data, BASE + 600, BASE + 600)[0], "dry")           # (a few minutes off is nothing)
        self.assertEqual(judge(data, BASE - 300, BASE - 300)[0], "dry")

    def test_an_answer_without_its_own_now_is_judged_by_the_clock_alone(self):
        self.assertEqual(self.judge([0, 0, 0, 0, 0, 0, 0, 0]), ("dry", None))
        self.assertNotIn("at", parse({"current": {"precipitation": 0.0}, "minutely_15": {"time": [W0], "precipitation": [0.0]}}))
        self.assertEqual(parse({"current": {"precipitation": 0.0, "time": W0}})["at"], float(W0))
        for bad in (None, "x", True, float("nan"), -5):
            self.assertNotIn("at", parse({"current": {"precipitation": 0.0, "time": bad}}), bad)

    def test_the_time_is_told_in_the_places_own_time(self):
        self.assertEqual(rainwatch.clock_text(W0 + 900, 3600), "09:15")        # (08:15 UTC, an hour east)
        self.assertEqual(rainwatch.clock_text(W0 + 900, -18000), "03:15")
        local = datetime.datetime.fromtimestamp(W0 + 900).strftime("%H:%M")
        self.assertEqual(rainwatch.clock_text(W0 + 900, None), local)


class Asking(Setup):
    def test_it_asks_when_it_starts_and_then_every_ten_minutes(self):
        self.assertEqual(EVERY, 600)
        self.look()
        self.assertEqual(len(self.fc.urls), 1)
        self.wait(595)
        self.assertEqual(len(self.fc.urls), 1)
        self.look(5)                                        # 600 seconds after the first question
        self.assertEqual(len(self.fc.urls), 2)
        self.wait(595)
        self.assertEqual(len(self.fc.urls), 2)
        self.look(5)
        self.assertEqual(len(self.fc.urls), 3)

    def test_it_never_asks_while_it_is_off(self):
        self.settings(rain_watch=False)
        self.wait(3600)
        self.assertEqual(self.fc.urls, [])

    def test_it_never_asks_without_a_light(self):
        self.settings(rain_watch_light="")
        self.wait(3600)
        self.assertEqual(self.fc.urls, [])
        self.settings(rain_watch_light="nothing:here")
        self.wait(3600)
        self.assertEqual(self.fc.urls, [])

    def test_it_stops_asking_when_it_is_switched_off(self):
        self.look()
        self.settings(rain_watch=False)
        self.rw.changed()
        self.wait(3600)
        self.assertEqual(len(self.fc.urls), 1)

    def test_switching_it_on_again_asks_again_at_once(self):
        self.look()
        self.settings(rain_watch=False)
        self.rw.changed()
        self.settings(rain_watch=True)
        self.rw.changed()
        self.look(5)
        self.assertEqual(len(self.fc.urls), 2)

    def test_it_asks_for_the_rain_and_sends_only_the_rounded_place(self):
        self.look()
        url = self.fc.urls[0]
        self.assertTrue(url.startswith("https://api.open-meteo.com/v1/forecast?"))
        for part in ("latitude=52.37", "longitude=4.89", "current=precipitation", "minutely_15=precipitation",
                     "forecast_minutely_15=8", "timeformat=unixtime", "timezone=auto"):
            self.assertIn(part, url)
        self.assertEqual(url.count("="), 7)

    def test_the_place_is_the_weather_looks_place_and_rounded(self):
        rw = RainWatch(self.m, fetch=self.fc, clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        self.settings(weather_place={"name": "Utrecht", "lat": 52.0907374, "lon": 5.1214201})
        try:
            rw.poll()
            self.assertIn("latitude=52.09&longitude=5.12", self.fc.urls[-1])
            self.settings(weather_place={})                 # (the middle of the country: the same code as the look)
            rw.poll(self.now + 1)
            lat, lon = self.m.engine.weather.place()[1:3]
            self.assertIn(f"latitude={lat:.2f}&longitude={lon:.2f}", self.fc.urls[-1])
            self.assertEqual(len(self.fc.urls), 2)          # (another place: asked at once)
        finally:
            rw.stop()

    def test_it_uses_the_fetch_function_of_the_weather_look_by_default(self):
        urls = []
        self.m.engine.weather._fetch = lambda url: urls.append(url) or self.fc.__class__(self)(url)
        rw = RainWatch(self.m, clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        try:
            rw.poll()
            self.assertEqual(len(urls), 1)
            self.assertIn("minutely_15=precipitation", urls[0])
        finally:
            rw.stop()


class Failing(Setup):
    def test_a_failed_question_keeps_the_last_answer_for_an_hour(self):
        self.rain_all_the_time()
        self.look()
        self.assertEqual(self.rw.state, "now")
        self.fc.error = OSError("no network")
        self.wait(1800)
        self.assertEqual(self.rw.state, "now")
        self.assertEqual(self.rw.painted, self.lamp.id)
        self.wait(1700)                                     # (3500 seconds after the answer: still trusted)
        self.assertEqual(self.rw.painted, self.lamp.id)

    def test_after_an_hour_the_light_goes_back_and_it_says_it_cant_tell(self):
        self.rain_all_the_time()
        self.look()
        self.fc.error = OSError("no network")
        self.wait(STALE + 10)
        self.assertEqual(self.rw.state, "unknown")
        self.assertIsNone(self.rw.painted)
        self.assertEqual(self.shown(), GREEN)
        self.assertEqual(self.rw.describe()["text"], "Can't tell right now")

    def test_nothing_is_shown_when_the_first_question_fails(self):
        self.fc.error = TimeoutError("slow")
        self.look()
        self.assertEqual(self.rw.state, "unknown")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rw.describe()["text"], "Can't tell right now")

    def test_an_answer_that_says_nothing_counts_as_a_failure(self):
        self.fc.raw = {"hello": "world"}
        self.look()
        self.assertEqual(self.rw.state, "unknown")
        self.assertEqual(self.rw._fails, 1)

    def test_it_backs_off_after_repeated_failures(self):
        self.assertEqual([retry_after(n) for n in range(1, 8)], [600, 1200, 2400, 3600, 3600, 3600, 3600])
        self.fc.error = OSError("down")
        self.look()
        self.assertEqual(len(self.fc.urls), 1)
        self.wait(595)
        self.assertEqual(len(self.fc.urls), 1)
        self.look(5)                                        # (10 minutes after the first)
        self.assertEqual(len(self.fc.urls), 2)
        self.wait(1195)
        self.assertEqual(len(self.fc.urls), 2)              # (the second wait is 20 minutes)
        self.look(5)
        self.assertEqual(len(self.fc.urls), 3)
        self.wait(2395)
        self.assertEqual(len(self.fc.urls), 3)              # (and the third 40)
        self.look(5)
        self.assertEqual(len(self.fc.urls), 4)

    def test_a_good_answer_brings_back_the_ten_minutes(self):
        self.fc.error = OSError("down")
        self.look()
        self.wait(600)
        self.assertEqual(self.rw._fails, 2)
        self.fc.error = None
        self.wait(1200)
        self.assertEqual((self.rw._fails, self.rw.state), (0, "dry"))
        asked = len(self.fc.urls)
        self.wait(600)
        self.assertEqual(len(self.fc.urls), asked + 1)

    def test_it_comes_back_by_itself_when_the_network_does(self):
        self.rain_in_ten_minutes()
        self.fc.error = OSError("down")
        self.wait(STALE + 600)
        self.assertEqual(self.rw.state, "unknown")
        self.fc.error = None
        self.wait(2400)
        self.assertEqual(self.rw.state, "soon")
        self.assertEqual(self.rw.painted, self.lamp.id)


class TheColor(Setup):
    def blue(self):
        self.rain_in_ten_minutes()
        self.look()
        return self.sent[-1]

    def test_a_steady_soft_blue_on_the_light(self):
        st = self.blue()
        self.assertEqual((st.color, st.mode, st.on, st.pulse), (BLUE, "color", True, 0))
        self.assertEqual(st.brightness, DIM)

    def test_the_color_is_the_rain_signal_and_the_same_for_everyone(self):
        self.assertEqual(signals.pick("rain", False), signals.pick("rain", True))
        r, g, b = signals.pick("rain", False)
        self.assertTrue(b > g > r)
        self.settings(colorblind_signals=True)
        self.assertEqual(self.blue().color, BLUE)

    def test_never_brighter_than_the_light_itself(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 20})
        self.assertEqual(self.blue().brightness, 20)

    def test_never_above_thirty_percent(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 100})
        self.assertEqual(self.blue().brightness, 30)

    def test_a_very_dim_light_still_shows_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 3})
        self.assertEqual(self.blue().brightness, DIM_LEAST)

    def test_an_effect_light_shows_a_plain_color_without_a_pulse(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow", "pulse": 40})
        st = self.blue()
        self.assertEqual((st.mode, st.color, st.pulse), ("color", BLUE, 0))

    def test_the_saved_state_is_never_changed(self):
        self.blue()
        self.assertEqual(self.m.states[self.lamp.id].color, GREEN)
        self.assertEqual(self.m.states[self.lamp.id].brightness, 60)
        self.assertNotIn(self.lamp.id, [i for i, s in self.m.config["states"].items() if s.get("color") == BLUE])


class HoldingAndGivingBack(Setup):
    def test_nothing_changes_while_it_is_dry(self):
        self.wait(1800)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.rw.painted)
        self.assertEqual(self.rw.state, "dry")

    def test_the_light_turns_blue_when_rain_is_forecast_and_comes_back_when_it_is_dry(self):
        self.rain_in_ten_minutes()
        self.look()
        self.assertEqual(self.rw.painted, self.lamp.id)
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertIsNone(self.rw.painted)
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])
        self.assertEqual(self.sent[-1].color, GREEN)

    def test_raining_now_shows_it(self):
        self.fc.current = 0.8
        self.look()
        self.assertEqual((self.rw.state, self.shown()), ("now", BLUE))

    def test_rain_that_is_further_off_than_30_minutes_shows_nothing(self):
        self.fc.steps = [0, 0, 0, 0, 3.0, 3.0, 3.0, 3.0]
        self.look()
        self.assertEqual((self.rw.state, self.sent), ("dry", []))

    def test_the_answer_getting_older_moves_the_window(self):
        self.fc.raw = {"current": {"precipitation": 0.0}, "utc_offset_seconds": 3600,
                       "minutely_15": {"time": [W0 + 900 * k for k in range(8)], "precipitation": [0, 0, 0, 0, 0.5, 0, 0, 0]}}
        self.look()                                             # (the rain starts at W0 + 2700: in 40 minutes, not yet)
        self.assertEqual(self.rw.state, "dry")
        self.wait(900)                                          # (the same answer, 15 minutes later: now it starts in 25)
        self.assertEqual(self.rw.state, "soon")
        self.assertEqual(self.shown(), BLUE)

    def test_switching_it_off_gives_the_light_back(self):
        self.rain_in_ten_minutes()
        self.look()
        self.settings(rain_watch=False)
        self.rw.changed()
        self.assertEqual(self.sent[-1].color, GREEN)
        self.assertIsNone(self.rw.painted)
        self.assertEqual(self.rw.state, "off")
        self.assertEqual(self.rw.describe()["text"], "")

    def test_choosing_no_light_gives_it_back(self):
        self.rain_in_ten_minutes()
        self.look()
        self.settings(rain_watch_light="")
        self.rw.changed()
        self.assertEqual(self.sent[-1].color, GREEN)
        self.assertIsNone(self.rw.painted)

    def test_choosing_another_light_moves_it_at_once_without_a_question(self):
        other = lk.Keyboard("wled:2", "wled", 10)
        self.m._register(other)
        self.m.workers[other.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[other.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
        self.rain_in_ten_minutes()
        self.look()
        asked = len(self.fc.urls)
        self.settings(rain_watch_light=other.id)
        self.rw.changed()
        self.assertEqual([s.color for s in self.sent[-2:]], [GREEN, BLUE])
        self.assertEqual(self.rw.painted, other.id)
        self.assertEqual(len(self.fc.urls), asked)

    def test_the_app_ending_gives_the_light_back(self):
        self.rain_in_ten_minutes()
        self.look()
        self.rw.stop()
        self.assertEqual(self.sent[-1].color, GREEN)
        self.assertIsNone(self.rw.painted)
        self.look(5)
        self.assertEqual(self.rw.state, "off")

    def test_a_light_that_is_gone_is_not_used(self):
        self.settings(rain_watch_light="nothing:here")
        self.assertEqual((self.rw.light_id(), self.rw.wanted()), ("", False))
        self.assertEqual(self.look(), "off")

    def test_a_light_that_is_off_stays_off(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": GREEN})
        self.rain_in_ten_minutes()
        self.wait(120)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.rw.painted)

    def test_a_light_that_is_switched_on_meanwhile_gets_it(self):
        self.m.states[self.lamp.id] = LightState.from_dict({"on": False, "mode": "color", "color": GREEN})
        self.rain_in_ten_minutes()
        self.wait(60)
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": GREEN, "brightness": 50})
        self.look(5)
        self.assertEqual(self.shown(), BLUE)

    def test_a_light_that_is_left_alone_is_left_alone(self):
        self.m.config.data["locked"] = [self.lamp.id]
        self.rain_in_ten_minutes()
        self.wait(120)
        self.assertEqual(self.sent, [])

    def test_a_light_that_is_off_line_waits(self):
        self.lamp.online = False
        self.rain_in_ten_minutes()
        self.wait(60)
        self.assertEqual(self.sent, [])
        self.lamp.online = True
        self.look(5)
        self.assertEqual(self.shown(), BLUE)

    def test_an_effect_doesnt_draw_over_it(self):
        self.lamp.streaming = True
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow"})
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.rain_in_ten_minutes()
        self.look()
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])

    def test_a_program_pulse_does_not_go_over_it(self):
        self.rain_in_ten_minutes()
        self.look()
        self.assertEqual(self.m.attention._takeable([self.lamp.id]), [])
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertEqual(self.m.attention._takeable([self.lamp.id]), [self.lamp.id])

    def test_the_night_limit_and_key_overlays_resend_the_blue_not_the_look(self):
        self.rain_in_ten_minutes()
        self.look()
        real = self.m.states[self.lamp.id]
        shown = self.m.micmute.effective(self.lamp.id, real)
        self.assertEqual((shown.color, shown.brightness), (BLUE, DIM))
        self.assertIs(self.m.micmute.effective("other:light", real), real)
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertIs(self.m.micmute.effective(self.lamp.id, real), real)

    def test_a_light_that_comes_back_online_is_blue_again(self):
        self.rain_in_ten_minutes()
        self.look()
        self.sent.clear()
        self.rw.repaint(self.lamp.id)
        self.assertEqual([s.color for s in self.sent], [BLUE])
        self.rw.repaint("other:light")
        self.assertEqual(len(self.sent), 1)

    def test_a_balance_window_keeps_its_white(self):
        self.m._white[self.lamp.id] = LightState.from_dict({"on": True, "color": "#ffffff"})
        self.rain_in_ten_minutes()
        self.look()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rw.painted, self.lamp.id)


class ChangedMeanwhile(Setup):
    def setUp(self):
        super().setUp()
        self.rain_in_ten_minutes()
        self.look()

    def test_a_change_by_hand_shows_and_is_not_painted_over(self):
        mine = self.m.states[self.lamp.id]
        self.m.states[self.lamp.id] = mine.patched({"color": "#0000ff"})
        self.look(5)
        self.assertIsNone(self.rw.painted)
        self.assertEqual(len(self.sent), 1)
        self.look(300)
        self.assertEqual(len(self.sent), 1)
        self.assertIs(self.m.micmute.effective(self.lamp.id, self.m.states[self.lamp.id]), self.m.states[self.lamp.id])

    def test_choosing_another_light_after_changing_the_first_gives_the_rain_a_light(self):
        other = lk.Keyboard("wled:2", "wled", 10)
        self.m._register(other)
        self.m.workers[other.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.states[other.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
        self.rain_in_ten_minutes()
        self.look(5)
        self.assertEqual(self.rw.painted, self.lamp.id)
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"color": "#123456"})      # (you change the light that shows it)
        self.look(5)
        self.assertIsNone(self.rw.painted)
        self.settings(rain_watch_light=other.id)                                                 # (and then choose another one: it's raining)
        self.rw.changed()
        self.assertEqual(self.rw.painted, other.id)
        self.assertEqual(self.sent[-1].color, BLUE)

    def test_the_next_rain_shows_again_after_a_dry_spell(self):
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"color": "#0000ff"})
        self.look(5)
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertEqual(self.rw.state, "dry")
        self.rain_in_ten_minutes()
        self.wait(EVERY)
        self.assertEqual(self.sent[-1].color, BLUE)
        self.assertEqual(self.rw.painted, self.lamp.id)

    def test_switching_the_light_off_meanwhile_keeps_it_off(self):
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"on": False})
        self.wait(300)
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.rw.painted)

    def test_the_light_show_starting_keeps_the_blue_on_top(self):
        self.m.states[self.lamp.id] = self.m.states[self.lamp.id].patched({"mode": "effect", "effect": "music_show"})
        self.look(5)
        self.assertEqual(self.rw.painted, self.lamp.id)
        self.assertEqual(self.sent[-1].color, BLUE)
        self.assertNotIn(self.lamp.id, [d.id for d, _ in self.m.stream_targets()])
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertIs(self.sent[-1], self.m.states[self.lamp.id])


class QuietHoursAndTheNightLimit(Setup):
    def test_quiet_hours_do_not_hold_it_back(self):
        self.settings(quiet_hours={"on": True, "from": "00:00", "to": "23:59", "baby": True, "scripts": True, "same_as_night": False})
        self.m.quiet = QuietHours(self.m, clock=lambda: datetime.datetime(2026, 11, 30, 12, 0))
        self.assertTrue(self.m.quiet.active())
        self.rain_in_ten_minutes()
        self.look()
        self.assertEqual(self.shown(), BLUE)

    def test_the_night_limit_keeps_the_blue_under_the_new_ceiling(self):
        self.rain_in_ten_minutes()
        self.look()
        self.sent.clear()
        night = datetime.datetime(2026, 11, 30, 23, 30).timestamp()
        self.settings(night_limit={"on": True, "from": "23:00", "to": "07:00", "max": 10})
        self.assertTrue(self.m.night.tick(night))
        self.assertEqual(self.lamp.cap, 10)
        self.assertEqual((self.sent[-1].color, self.sent[-1].brightness), (BLUE, DIM))      # (the blue, and the device's cap does the rest)
        self.assertEqual(self.m.states[self.lamp.id].color, GREEN)
        self.assertTrue(self.m.night.tick(night + 12 * 3600))
        self.assertEqual((self.sent[-1].color, self.sent[-1].brightness), (BLUE, DIM))


class ThreeOverlaysOnOneLight(Setup):
    """The muted microphone, no internet and rain on the way can all want one light. The mute is in front, then
    no internet, then rain; whatever the order they come and go in, the light shows the first of those that
    are on, and when the last one leaves it has its own look back."""
    COLORS = {"mute": RED, "net": ORANGE_RED, "rain": BLUE}
    ORDER = ("mute", "net", "rain")

    def setUp(self):
        super().setUp()
        self.settings(net_watch=True, net_watch_light=self.lamp.id, mic_mute_light=self.lamp.id)
        self.on = set()

    def start(self, which):
        if which == "mute":
            self.m.micmute._show(True)
        elif which == "net":
            self.flags = DOWN
            self.wait(30)
        else:
            self.rain_in_ten_minutes()
            self.wait(EVERY)
        self.on.add(which)

    def end(self, which):
        if which == "mute":
            self.m.micmute._show(False)
        elif which == "net":
            self.flags = UP
        else:
            self.fc.steps = [0] * 8
            self.wait(EVERY)
        self.on.discard(which)

    def expected(self):
        for which in self.ORDER:
            if which in self.on:
                return self.COLORS[which]
        return GREEN

    def check(self, what):
        self.wait(10)               # (what waits behind one that let go takes the light within a look or two)
        self.assertEqual(self.shown(), self.expected(), f"{what} (on: {sorted(self.on)})")

    def test_every_order_of_starting_and_every_order_of_ending(self):
        for coming in itertools.permutations(self.ORDER):
            for going in itertools.permutations(self.ORDER):
                with self.subTest(coming=coming, going=going):
                    self.sent.clear()
                    for which in coming:
                        self.start(which)
                        self.check(f"{which} started")
                    self.assertEqual(self.shown(), RED)
                    for which in going:
                        self.end(which)
                        self.check(f"{which} ended")
                    self.assertEqual(self.shown(), GREEN)
                    self.assertEqual({self.rw.painted, self.nw.painted, self.m.micmute.painted}, {None})

    def test_nothing_is_ever_sent_to_the_light_that_isnt_one_of_the_three_colors_while_one_is_on(self):
        for coming in itertools.permutations(self.ORDER):
            with self.subTest(coming=coming):
                self.sent.clear()
                for which in coming:
                    self.start(which)
                    seen = [s.color for s in self.sent]
                    self.assertNotIn(GREEN, seen, f"{which} started: the light's own look went out between")
                for which in coming:
                    self.end(which)
                    if self.on:
                        self.wait(10)
                        self.assertNotEqual(self.shown(), GREEN)
                self.wait(10)

    def test_the_rain_waits_behind_the_mute_and_comes_back_when_it_ends(self):
        self.start("mute")
        self.start("rain")
        self.assertEqual(self.shown(), RED)
        self.assertEqual(self.rw.painted, self.lamp.id)         # (it has the light, behind the red)
        self.end("mute")
        self.assertEqual(self.shown(), BLUE)                    # (and the light goes to the blue, not to its own look)

    def test_the_rain_waits_behind_no_internet_and_comes_back_when_it_is_back(self):
        self.start("net")
        self.start("rain")
        self.assertEqual(self.shown(), ORANGE_RED)
        self.sent.clear()
        self.end("net")
        self.wait(10)
        self.assertEqual([s.color for s in self.sent], [BLUE])      # (the blue, and the light's own look never)

    def test_the_effective_chain_goes_mute_then_net_then_rain(self):
        real = self.m.states[self.lamp.id]
        self.start("rain")
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, BLUE)
        self.start("net")
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, ORANGE_RED)
        self.start("mute")
        self.assertEqual(self.m.micmute.effective(self.lamp.id, real).color, RED)

    def test_the_stop_of_one_does_not_wipe_the_others_when_the_app_ends(self):
        self.start("rain")
        self.start("net")
        self.rw.stop()
        self.assertEqual(self.shown(), ORANGE_RED)              # (no look of its own went over the warning)
        self.nw.stop()
        self.assertEqual(self.shown(), GREEN)


class TheHistory(Setup):
    def words(self):
        return [(c["what"], c["by"], c.get("kind")) for c in self.m.change_log()]

    def test_the_start_and_the_end_are_told_as_signals_once(self):
        self.rain_in_ten_minutes()
        self.look()
        self.wait(300)
        self.assertEqual(self.words(), [("Rain on the way: showing it on Desk strip", "Rain watch", "signal")])
        self.fc.current = 0.5                                   # (it starts to rain: still the same one)
        self.wait(EVERY)
        self.assertEqual(len(self.words()), 1)
        self.fc.current, self.fc.steps = 0.0, [0] * 8
        self.wait(EVERY)
        self.wait(300)
        self.assertEqual(self.words(), [("No more rain expected", "Rain watch", "signal"),
                                        ("Rain on the way: showing it on Desk strip", "Rain watch", "signal")])
        self.assertEqual(self.m.change_log()[0]["lights"], ["Desk strip"])

    def test_no_light_to_show_it_means_no_entry(self):
        self.m.set_power_all(False)
        self.m._changes.clear()
        self.rain_in_ten_minutes()
        self.wait(EVERY)
        self.fc.steps = [0] * 8
        self.wait(EVERY)
        self.assertEqual(self.m.change_log(), [])

    def test_a_dry_day_tells_nothing(self):
        self.wait(1800)
        self.assertEqual(self.m.change_log(), [])

    def test_losing_the_forecast_gives_the_light_back_without_saying_no_more_rain(self):
        self.rain_all_the_time()
        self.look()
        self.fc.error = OSError("down")
        self.wait(STALE + 10)
        self.assertEqual([w for w, _, _ in self.words()], ["Rain on the way: showing it on Desk strip"])

    def test_signals_have_no_undo_step(self):
        self.rain_in_ten_minutes()
        self.look()
        self.assertEqual(self.m.change_log()[0]["kind"], "signal")


class WhatTheWindowSees(Setup):
    def test_the_four_lines(self):
        self.assertEqual(self.rw.describe()["text"], "")                 # (not asked yet)
        self.rw.changed()
        self.assertEqual(self.rw.describe()["text"], "")
        self.look()
        self.assertEqual(self.rw.describe()["text"], "Dry for the next 30 minutes")
        self.rain_in_ten_minutes()
        self.wait(EVERY)
        self.assertEqual(self.rw.describe()["text"], "Rain expected around 09:30")      # (asked again 10 minutes later: the rain is in 10 minutes from then)
        self.assertTrue(self.rw.describe()["shown"])
        self.fc.steps, self.fc.current = [0] * 8, 0.6
        self.wait(EVERY)
        self.assertEqual(self.rw.describe()["text"], "Raining now")
        self.fc.error = OSError("down")
        self.wait(STALE + 10)
        self.assertEqual(self.rw.describe()["text"], "Can't tell right now")

    def test_nothing_to_say_while_it_is_off(self):
        self.settings(rain_watch=False)
        d = self.rw.describe()
        self.assertEqual((d["on"], d["state"], d["text"], d["shown"]), (False, "off", "", False))
        self.assertEqual(self.rw.summary(), "off")

    def test_the_report_names_it(self):
        self.look()
        self.assertIn(self.lamp.id, self.rw.summary())
        self.assertIn("dry", self.rw.summary())
        self.settings(rain_watch_light="")
        self.assertEqual(self.rw.summary(), "on (no light chosen)")

    def test_the_overview_says_it_when_on_and_not_when_off(self):
        got = [i for i in automatic_overview(self.m) if i["id"] == "rain_watch"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "Rain on the way")
        self.assertEqual(got[0]["detail"], "Desk strip turns a soft blue while rain is expected in the next 30 minutes.")
        self.assertEqual(got[0]["go"], "rain-watch")
        self.settings(rain_watch=False)
        self.assertEqual([i for i in automatic_overview(self.m) if i["id"] == "rain_watch"], [])

    def test_the_overview_copes_with_a_light_that_is_gone(self):
        self.settings(rain_watch_light="nothing:here")
        got = [i for i in automatic_overview(self.m) if i["id"] == "rain_watch"]
        self.assertIn("a light that isn't here", got[0]["detail"])


class Settings(Setup):
    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Config(Path(tmp) / "config.json")["settings"]
            self.assertEqual((s["rain_watch"], s["rain_watch_light"]), (False, ""))

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        s = self.m.config["settings"]
        self.assertTrue(api.set_setting("rain_watch", False)["ok"])
        self.assertIs(s["rain_watch"], False)
        self.assertFalse(api.set_setting("rain_watch", "abc")["ok"])
        self.assertFalse(api.set_setting("rain_watch", 5)["ok"])
        self.assertTrue(api.set_setting("rain_watch_light", self.lamp.id)["ok"])
        self.assertFalse(api.set_setting("rain_watch_light", "nothing:here")["ok"])
        self.assertEqual(s["rain_watch_light"], self.lamp.id)
        self.assertTrue(api.set_setting("rain_watch_light", "")["ok"])
        self.assertEqual(s["rain_watch_light"], "")

    def test_a_hostile_light_value_is_cleaned(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertFalse(api.set_setting("rain_watch_light", "x" * 5000)["ok"])
        self.assertFalse(api.set_setting("rain_watch_light", ["a"])["ok"])
        self.assertEqual(self.m.config["settings"]["rain_watch_light"], self.lamp.id)

    def test_switching_it_on_through_the_api_gives_the_light_the_blue_later_not_now(self):
        self.settings(rain_watch=False)
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertTrue(api.set_setting("rain_watch", True)["ok"])
        self.assertEqual(self.rw.state, "checking")
        self.assertEqual((self.sent, self.fc.urls), ([], []))           # (the question comes from the thread, not from the switch)

    def test_the_window_gets_it_with_everything_else(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertEqual(api._m.rainwatch.describe()["light"], self.lamp.id)

    def test_the_manager_has_one_and_stops_it(self):
        real = DeviceManager(Config(Path(self.tmp.name) / "other.json"))
        self.assertIsInstance(real.rainwatch, RainWatch)
        real.rainwatch.stop()
        real._stop.set()


class TheThread(Setup):
    def test_the_thread_only_runs_while_it_is_wanted(self):
        rw = RainWatch(self.m, fetch=self.fc, place=lambda: (52.37, 4.89), clock=lambda: self.now, wall=lambda: self.wall)
        try:
            self.settings(rain_watch=False)
            rw.sync()
            self.assertFalse(rw.running())
            self.settings(rain_watch=True)
            rw.sync()
            self.assertTrue(rw.running())
        finally:
            rw.stop()
            if rw._thread is not None:
                rw._thread.join(5)
        self.assertFalse(rw.running())


if __name__ == "__main__":
    unittest.main()
