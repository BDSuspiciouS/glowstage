import unittest

import numpy as np

from glowstage import weather
from glowstage.effects import EFFECTS, Effect
from glowstage.state import LightState
from glowstage.weather import Weather
from tests.parallel import pmap

LOOK = EFFECTS["weather"]
FPS = 30


def answer(code=0, temp=12.0, day=1, cloud=10):
    return {"current": {"weather_code": code, "temperature_2m": temp, "is_day": day, "cloud_cover": cloud,
                        "precipitation": 0.0, "wind_speed_10m": 5.0}}


class Fetcher:
    """Stands in for the network: records every url and answers from a list (an Exception is raised)."""
    def __init__(self, *answers):
        self.urls, self.answers = [], list(answers)

    def __call__(self, url):
        self.urls.append(url)
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


def make(fetch, settings=None):
    settings = {} if settings is None else settings
    return Weather(lambda: settings, fetch, region=lambda: ("Testland", 52.0, 5.0)), settings


def ask(w, now):
    got = w.request(now)
    w.wait()
    return got


class Codes(unittest.TestCase):
    def test_wmo_codes_become_kinds(self):
        want = {0: "sunny", 1: "sunny", 2: "clouds", 3: "overcast", 45: "fog", 48: "fog", 51: "rain", 55: "rain",
                61: "rain", 65: "rain", 66: "rain", 71: "snow", 75: "snow", 77: "snow", 80: "rain", 82: "rain",
                85: "snow", 86: "snow", 95: "storm", 96: "storm", 99: "storm"}
        for code, kind in want.items():
            self.assertEqual(weather.classify(code)[0], kind, code)

    def test_every_listed_code_has_a_known_kind_and_words(self):
        for code, (kind, words) in weather.WMO.items():
            self.assertIn(kind, weather.KINDS, code)
            self.assertTrue(words)

    def test_an_unknown_code_follows_the_cloud_cover(self):
        self.assertEqual(weather.classify(123, 5)[0], "sunny")
        self.assertEqual(weather.classify(123, 50)[0], "clouds")
        self.assertEqual(weather.classify(123, 95)[0], "overcast")
        self.assertEqual(weather.classify("x", None)[0], "overcast")

    def test_the_answer_is_read_and_junk_is_refused(self):
        w = weather.parse(answer(61, 7.4, 0, 90))
        self.assertEqual((w["kind"], w["words"], w["day"], w["temp"]), ("rain", "Light rain", False, 7.4))
        self.assertEqual(weather.words(w), "Light rain, 7 °C")
        for bad in (None, [], {}, {"current": 5}, {"current": {}}, {"current": {"weather_code": "x"}},
                    {"current": {"weather_code": True}}):
            self.assertIsNone(weather.parse(bad))
        odd = weather.parse(answer(0, 9999, 1, -5))
        self.assertIsNone(odd["temp"])
        self.assertIsNone(odd["cloud"])
        self.assertEqual(weather.words(odd), "Clear sky")

    def test_no_temperature_still_has_words(self):
        self.assertEqual(weather.words({"words": "Fog", "temp": None}), "Fog")
        self.assertEqual(weather.words(None), "")


class Asking(unittest.TestCase):
    def test_it_asks_once_when_the_look_starts_and_gives_the_answer(self):
        f = Fetcher(answer(61))
        w, _ = make(f)
        self.assertIsNone(w.request(1000.0))            # (not here yet: the question is on its way)
        w.wait()
        self.assertEqual(len(f.urls), 1)
        self.assertEqual(w.request(1001.0)["kind"], "rain")
        self.assertEqual(len(f.urls), 1)

    def test_only_what_is_needed_is_sent(self):
        f = Fetcher(answer())
        w, _ = make(f)
        ask(w, 0.0)
        url = f.urls[0]
        self.assertTrue(url.startswith("https://api.open-meteo.com/v1/forecast?"))
        self.assertIn("latitude=52.00&longitude=5.00", url)
        self.assertIn("current=weather_code,temperature_2m,is_day,cloud_cover,precipitation,wind_speed_10m", url)
        self.assertEqual(url.count("&"), 2)            # nothing but the place and the fields

    def test_at_most_once_every_15_minutes(self):
        f = Fetcher(answer())
        w, _ = make(f)
        ask(w, 0.0)
        for now in range(1, 899, 7):
            w.request(float(now))
            w.wait()
        self.assertEqual(len(f.urls), 1)
        ask(w, 900.0)
        self.assertEqual(len(f.urls), 2)
        ask(w, 901.0)
        self.assertEqual(len(f.urls), 2)

    def test_it_never_asks_unless_something_asks_for_the_weather(self):
        f = Fetcher(answer())
        make(f)
        w, _ = make(f)
        w.describe()                # (the window showing the look's options doesn't count)
        self.assertEqual((f.urls, w.asked), ([], 0))

    def test_a_failed_question_keeps_the_last_weather_and_waits_the_15_minutes_too(self):
        f = Fetcher(answer(71), OSError("offline"))
        w, _ = make(f)
        ask(w, 0.0)
        self.assertEqual(ask(w, 900.0)["kind"], "snow")
        ask(w, 1000.0)
        self.assertEqual(len(f.urls), 2)

    def test_old_weather_is_dropped_after_three_hours(self):
        f = Fetcher(answer(71), OSError("offline"))
        w, _ = make(f)
        ask(w, 0.0)
        self.assertIsNotNone(ask(w, weather.STALE - 1))
        self.assertIsNone(ask(w, weather.STALE + 1))
        self.assertEqual(w.describe(now=weather.STALE + 1)["text"], "")

    def test_no_answer_at_all_is_none(self):
        w, _ = make(Fetcher(OSError("offline")))
        self.assertIsNone(ask(w, 0.0))
        self.assertEqual(w.describe()["text"], "")
        w2, _ = make(Fetcher({"nonsense": 1}))
        self.assertIsNone(ask(w2, 0.0))

    def test_another_place_asks_at_once_and_forgets_the_old_weather(self):
        f = Fetcher(answer(0), answer(75))
        w, settings = make(f)
        ask(w, 0.0)
        settings["weather_place"] = {"name": "Utrecht", "lat": 52.09083, "lon": 5.12222}
        self.assertIsNone(w.request(10.0))
        w.wait()
        self.assertEqual(len(f.urls), 2)
        self.assertIn("latitude=52.09&longitude=5.12", f.urls[1])
        self.assertEqual(w.request(11.0)["kind"], "snow")

    def test_the_place_is_yours_or_the_middle_of_your_country(self):
        w, settings = make(Fetcher(answer()))
        self.assertEqual(w.place(), ("Testland", 52.0, 5.0, False))
        settings["weather_place"] = {"name": "Utrecht", "lat": 52.0908, "lon": 5.1222}
        self.assertEqual(w.place(), ("Utrecht", 52.09, 5.12, True))
        settings["weather_place"] = {"name": "", "lat": 1, "lon": 1}        # (a broken one is not used)
        self.assertEqual(w.place()[3], False)

    def test_what_the_options_show(self):
        w, _ = make(Fetcher(answer(61, 7.0)))
        self.assertEqual(w.describe()["text"], "")
        ask(w, 0.0)
        d = w.describe(1.0)         # (on the test's own clock: the PC's would say the weather is hours old once it has run that long)
        self.assertEqual((d["place"], d["text"], d["kind"], d["chosen"]), ("Testland", "Light rain, 7 °C", "rain", False))


class Towns(unittest.TestCase):
    RESULT = {"results": [
        {"name": "Utrecht", "latitude": 52.09083, "longitude": 5.12222, "country": "The Netherlands", "admin1": "Utrecht"},
        {"name": "Utrecht", "latitude": -27.65862, "longitude": 30.32166, "country": "South Africa", "admin1": "KwaZulu-Natal"},
        {"name": "Utrecht", "latitude": 52.09083, "longitude": 5.12222, "country": "The Netherlands", "admin1": "Utrecht"},
        {"name": "Utrecht", "latitude": 999, "longitude": 5, "country": "Nowhere"},
        {"name": "  ", "latitude": 1, "longitude": 1},
        {"latitude": 1, "longitude": 1},
        "junk",
        {"name": "Utrechtse Heuvelrug", "latitude": 52.0, "longitude": 5.4, "country": "The Netherlands"},
        {"name": "Utrechtsestraat", "latitude": "x", "longitude": 4},
    ]}

    def test_matches_are_cleaned(self):
        found = weather.matches(self.RESULT)
        self.assertEqual([m["label"] for m in found], [
            "Utrecht, The Netherlands", "Utrecht, KwaZulu-Natal, South Africa", "Utrechtse Heuvelrug, The Netherlands"])
        self.assertEqual((found[0]["lat"], found[0]["lon"]), (52.09, 5.12))
        self.assertEqual(set(found[0]), {"name", "lat", "lon", "region", "country", "label"})

    def test_at_most_five_and_no_results_is_empty(self):
        many = {"results": [{"name": f"Town {i}", "latitude": i, "longitude": i} for i in range(9)]}
        self.assertEqual(len(weather.matches(many)), 5)
        for empty in ({}, {"results": None}, {"results": []}, None, [], "x"):
            self.assertEqual(weather.matches(empty), [])

    def test_the_search_sends_only_the_name(self):
        f = Fetcher(self.RESULT)
        weather.search("  Utrecht \n", f)
        self.assertEqual(f.urls, ["https://geocoding-api.open-meteo.com/v1/search?name=Utrecht&count=5&language=en"])

    def test_the_name_is_tidied_and_encoded(self):
        self.assertEqual(weather.clean_query("  Den \t Haag\n"), "Den Haag")
        self.assertEqual(weather.clean_query("x"), "")
        self.assertEqual(len(weather.clean_query("a" * 200)), 60)
        f = Fetcher({})
        weather.search("Sint Maarten & co", f)
        self.assertIn("name=Sint+Maarten+%26+co&", f.urls[0])
        with self.assertRaises(ValueError):
            weather.search(" ", f)
        self.assertEqual(len(f.urls), 1)

    def test_no_network_is_a_plain_error(self):
        with self.assertRaises(ValueError) as e:
            weather.search("Utrecht", Fetcher(OSError("offline")))
        self.assertIn("Open-Meteo", str(e.exception))

    def test_a_chosen_place_is_saved_clean(self):
        self.assertEqual(weather.clean_place({"name": " Utrecht ", "lat": "52.09083", "lon": 5.12222}),
                         {"name": "Utrecht", "lat": 52.09, "lon": 5.12})
        for bad in (None, {}, "x", {"name": "A", "lat": 91, "lon": 0}, {"name": "A", "lat": 0, "lon": 181},
                    {"name": "A", "lat": float("nan"), "lon": 0}, {"name": "A", "lat": None, "lon": 0}):
            self.assertEqual(weather.clean_place(bad), {})
        extra = weather.clean_place({"name": "A", "lat": 1, "lon": 2, "ip": "1.2.3.4"})
        self.assertEqual(set(extra), {"name", "lat", "lon"})


def render_all(w, seconds=20, n=12, ctx=None, st=None, mem=None):
    mem = {} if mem is None else mem
    st = st or LightState(speed=50)
    ctx = {"weather": w, **(ctx or {})}
    return np.array([LOOK.render(i / FPS, n, st, mem, ctx) for i in range(int(seconds * FPS))], float)


def sample(kind, day=True, temp=12.0):
    return {"kind": kind, "words": kind, "temp": temp, "day": day, "cloud": 50.0, "rain": 0.0, "wind": 0.0}


def _flash_starts(job) -> list:
    """The frames where a flash starts in a minute of one kind of weather, worked out in a helper process
    (see tests.parallel)."""
    kind, fps = job
    out = np.array([LOOK.render(i / 100, 3, LightState(speed=100), mem, {"weather": sample(kind), "fps": fps})
                    for mem in [{}] for i in range(100 * 60)], float)
    lum = out.sum(axis=2).mean(axis=1)
    jump = np.where(np.diff(lum) > 60)[0]
    starts = []
    for j in jump:      # a flash is a rise after calm: merge the rises of one flash (within 0.05 s)
        if not starts or j - starts[-1] > 5:
            starts.append(int(j))
    return starts


class Colors(unittest.TestCase):
    def test_it_is_an_ordinary_look(self):
        self.assertIsInstance(LOOK, Effect)
        self.assertEqual((LOOK.id, LOOK.name, LOOK.group), ("weather", "Weather outside", "animation"))
        self.assertEqual(LOOK.describe()["uses"], [])
        self.assertTrue(LOOK.flows)

    def test_every_kind_day_and_night_stays_in_range(self):
        for kind in weather.KINDS:
            for day in (True, False):
                for temp in (-30.0, 0.0, 12.0, 35.0, None):
                    out = render_all(sample(kind, day, temp), seconds=8, n=7)
                    self.assertEqual(out.shape[1:], (7, 3))
                    self.assertTrue(((out >= 0) & (out <= 255)).all(), (kind, day, temp))

    def test_no_weather_is_a_calm_soft_warm_white(self):
        out = render_all(None, seconds=3, n=4)
        self.assertTrue((out == out[0, 0]).all())
        r, g, b = out[0, 0]
        self.assertTrue(r > g > b and 80 < r < 200)

    def test_the_weathers_look_different(self):
        mean = {k: render_all(sample(k), seconds=6, n=9).mean(axis=(0, 1)) for k in weather.KINDS}
        self.assertTrue(mean["sunny"][0] > mean["sunny"][2] * 1.3)        # warm
        self.assertTrue(mean["overcast"][2] > mean["overcast"][0])        # grey-blue
        self.assertTrue(mean["rain"][2] > mean["rain"][0])                # cool blue
        self.assertTrue(mean["snow"][2] > mean["snow"][0])
        self.assertTrue(abs(mean["fog"][0] - mean["fog"][2]) < 40)        # pale, almost neutral
        self.assertTrue(mean["fog"].sum() > mean["overcast"].sum() * 0.8)

    def test_night_is_dimmer_and_bluer(self):
        for kind in ("sunny", "clouds", "overcast", "fog"):
            d = render_all(sample(kind, True), seconds=6, n=5).mean(axis=(0, 1))
            n = render_all(sample(kind, False), seconds=6, n=5).mean(axis=(0, 1))
            self.assertLess(n.sum(), d.sum() * 0.5, kind)
            self.assertGreater(n[2] / n.sum(), d[2] / d.sum(), kind)

    def test_the_temperature_tints_a_little(self):
        cold = render_all(sample("sunny", True, -10.0), seconds=1, n=2)[0, 0]
        hot = render_all(sample("sunny", True, 35.0), seconds=1, n=2)[0, 0]
        mild = render_all(sample("sunny", True, 12.0), seconds=1, n=2)[0, 0]
        self.assertGreater(cold[2], mild[2])
        self.assertLess(cold[0], mild[0])
        self.assertGreater(hot[0], cold[0])
        self.assertLess(hot[2], mild[2])
        self.assertLess(abs(cold - mild).max(), 45)       # (a little)

    def test_sunny_and_fog_hold_still_and_clouds_drift_slowly(self):
        for kind in ("sunny", "fog"):
            out = render_all(sample(kind), seconds=10, n=6)
            self.assertTrue((out == out[0]).all(), kind)
        clouds = render_all(sample("clouds"), seconds=60, n=20)
        self.assertGreater(clouds.max() - clouds.min(), 20)                       # shade does drift
        self.assertLess(np.abs(np.diff(clouds, axis=0)).max(), 3)                  # ... but slowly, frame to frame

    def test_rain_and_snow_move_like_their_own_looks(self):
        for kind in ("rain", "snow"):
            a = render_all(sample(kind), seconds=4, n=30)
            self.assertGreater(np.ptp(a[:, :, 2], axis=0).max(), 10, kind)

    def test_flow_gives_every_light_its_part(self):
        left = {"flow": True, "span": (0.0, 0.5, "front")}
        right = {"flow": True, "span": (0.5, 1.0, "front")}
        a = render_all(sample("clouds"), seconds=4, n=10, ctx=left)
        b = render_all(sample("clouds"), seconds=4, n=10, ctx=right)
        self.assertFalse(np.array_equal(a, b))

    def test_nothing_ever_flashes_faster_than_three_a_second(self):
        """Only the thunderstorm flashes at all; count the frames that jump up in brightness, in any second."""
        jobs = [(kind, fps) for kind in weather.KINDS for fps in (100, 5)]     # (a light that updates slowly is shown a held flash instead)
        for (kind, fps), starts in zip(jobs, pmap(_flash_starts, jobs)):
            for s in starts:
                self.assertLessEqual(sum(1 for o in starts if 0 <= o - s < 100), 3, (kind, fps))
            if kind != "storm":
                self.assertEqual(len(starts), 0, (kind, fps))
            else:
                self.assertGreater(len(starts), 3)      # (the storm does strike)


if __name__ == "__main__":
    unittest.main()
