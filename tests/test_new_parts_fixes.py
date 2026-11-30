"""Fixes found in a review of the newest parts: weather, the app color, one program's sound and the
sound alerts. Nothing here touches the network, Windows' windows or a sound device: Windows is a
set of stand-ins and the sound is numpy arrays."""

import contextlib
import http.client
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import numpy as np

from glowstage import apploopback, appcolor, sound_alerts, weather
from glowstage.appcolor import AppColor
from glowstage.sound_alerts import SoundAlerts, Tracker, class_ids, class_names, clean_settings, leveled

NAMES = class_names()
IDS = class_ids(NAMES)


# ---- weather ----------------------------------------------------------------------------------

class WeatherFixes(unittest.TestCase):
    def test_a_weather_code_that_is_nan_or_infinite_is_not_an_answer(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertIsNone(weather.parse({"current": {"weather_code": bad, "cloud_cover": 50}}), bad)
        self.assertEqual(weather.classify(float("inf"), 10)[0], "sunny")      # (no crash either)

    def test_a_town_search_cut_off_half_way_says_it_could_not_reach_open_meteo(self):
        def cut_off(url):
            raise http.client.IncompleteRead(b"{", 100)
        with self.assertRaises(ValueError) as got:
            weather.search("Utrecht", fetch=cut_off)
        self.assertIn("Open-Meteo", str(got.exception))

    def test_an_answer_that_trickles_in_is_given_up_on(self):
        clock = [0.0]

        class Slow:
            def read1(self, n):
                clock[0] += 5.0         # (a bit every five seconds, for ever)
                return b" "

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        fake_time = NS(monotonic=lambda: clock[0])
        with mock.patch.object(weather.urllib.request, "urlopen", lambda req, timeout: Slow()), \
                mock.patch.object(weather, "time", fake_time):
            with self.assertRaises(OSError):
                weather.fetch_json("https://api.open-meteo.com/v1/forecast")
        self.assertLess(clock[0], 60)

    def test_a_normal_answer_is_read_whole(self):
        body = json.dumps({"current": {"weather_code": 0}}).encode()

        class Quick:
            def __init__(self):
                self.data = body

            def read1(self, n):
                out, self.data = self.data[:n], self.data[n:]
                return out

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(weather.urllib.request, "urlopen", lambda req, timeout: Quick()):
            self.assertEqual(weather.fetch_json("https://x.test/"), {"current": {"weather_code": 0}})


# ---- the app color ----------------------------------------------------------------------------

class FakeGdi:
    """Windows' icon and bitmap calls for read_icon: a monochrome icon (a mask, no color bitmap)."""
    def __init__(self, color=0, mask=222):
        self.deleted, self.destroyed, self.released = [], [], []
        self.color, self.mask = color, mask
        shell, u32, gdi = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()

        def extract(path, index, large, small, count):
            large._obj.value = 111
            return 1

        def get_icon_info(icon, info):
            info._obj.hbmColor, info._obj.hbmMask = self.color, self.mask
            return 1

        shell.ExtractIconExW.side_effect = extract
        u32.GetDC.return_value = 5
        u32.GetIconInfo.side_effect = get_icon_info
        u32.DestroyIcon.side_effect = lambda icon: self.destroyed.append(getattr(icon, "value", icon))
        u32.ReleaseDC.side_effect = lambda a, b: self.released.append(b)
        gdi.DeleteObject.side_effect = self.deleted.append
        self.dlls = {"shell32": shell, "user32": u32, "gdi32": gdi}

    def win_dll(self, name, *a, **k):
        return self.dlls[name]


class AppColorFixes(unittest.TestCase):
    def test_a_black_and_white_icon_lets_its_mask_go(self):
        fake = FakeGdi(color=0, mask=222)
        with mock.patch.object(appcolor.ctypes, "WinDLL", fake.win_dll):
            self.assertIsNone(appcolor.read_icon("C:/old.exe"))
        self.assertEqual(fake.deleted, [222])
        self.assertEqual(fake.destroyed, [111])
        self.assertEqual(fake.released, [5])

    def test_an_icon_with_nothing_to_let_go_deletes_nothing(self):
        fake = FakeGdi(color=0, mask=0)
        with mock.patch.object(appcolor.ctypes, "WinDLL", fake.win_dll):
            self.assertIsNone(appcolor.read_icon("C:/old.exe"))
        self.assertEqual(fake.deleted, [])
        self.assertEqual(fake.destroyed, [111])

    def test_a_program_whose_icon_failed_is_not_remembered_in_the_file(self):
        def icon(path):
            if "bad" in path:
                raise OSError("locked")
            img = np.zeros((32, 32, 4), np.uint8)
            img[:, :] = (0, 0, 255, 255)
            return img

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "colors.json"
            front = {"now": ("C:/apps/bad.exe", "x", 7)}
            ac = AppColor(lambda: {}, foreground=lambda: front["now"], icon=icon, name=lambda p: "N",
                          cache_file=cache, own_pid=1)
            ac.request(10.0)
            ac.wait()
            front["now"] = ("C:/apps/good.exe", "x", 8)
            ac.request(20.0)
            ac.wait()
            saved = json.loads(cache.read_text(encoding="utf-8"))["items"]
            self.assertEqual(len(saved), 1)
            self.assertTrue(next(iter(saved)).startswith("c:/apps/good.exe"))


# ---- one program's sound ----------------------------------------------------------------------

class LoopbackFixes(unittest.TestCase):
    def test_a_capture_client_is_let_go_when_the_start_fails(self):
        released = []

        def method(ptr, index, *argtypes):
            def call(*args):
                if index == 14:
                    args[1]._obj.value = 777
                if index == 10:
                    raise OSError("no start")
                return 0
            return call

        with mock.patch.object(apploopback, "_com", contextlib.nullcontext), \
                mock.patch.object(apploopback, "_activate", lambda pid: 555), \
                mock.patch.object(apploopback, "_method", method), \
                mock.patch.object(apploopback, "_release", released.append):
            with self.assertRaises(OSError):
                apploopback.Capture(9)
        self.assertEqual(released.count(777), 2)      # (once for each format that was tried)
        self.assertEqual(released.count(555), 2)


# ---- sound alerts -----------------------------------------------------------------------------

def manager(**sa):
    return NS(config={"settings": {"sound_alerts": {"on": True, "mic": "fake", **sa}}},
              my_groups=lambda: [], devices={}, attention=NS(notify=lambda *a, **k: 1))


class SoundAlertFixes(unittest.TestCase):
    def test_nan_or_infinite_sound_is_silence_not_something_to_score(self):
        for bad in (np.nan, np.inf, -np.inf):
            wave = np.full(sound_alerts.WINDOW, 0.05, dtype=np.float32)
            wave[100] = bad
            self.assertIsNone(leveled(wave), bad)
        self.assertIsNotNone(leveled(np.full(100, 0.05, dtype=np.float32)))

    def test_kinds_that_are_not_a_dict_are_refused_plainly(self):
        for bad in ([1], "x", 5):
            with self.assertRaises(ValueError):
                clean_settings({"kinds": bad}, {}, [], {})

    def test_a_restart_of_the_microphone_keeps_the_limit_of_one_alert_in_20_seconds(self):
        t = Tracker()
        t.update({"doorbell"}, {"doorbell"}, 100.0)
        self.assertEqual(t.update({"doorbell"}, {"doorbell"}, 100.5), ["doorbell"])
        t.reset(keep_last=True)
        t.update({"doorbell"}, {"doorbell"}, 105.0)
        self.assertEqual(t.update({"doorbell"}, {"doorbell"}, 105.5), [])
        t.reset()
        t.update({"doorbell"}, {"doorbell"}, 106.0)
        self.assertEqual(t.update({"doorbell"}, {"doorbell"}, 106.5), ["doorbell"])

    def _run(self, alerts, until):
        with mock.patch.object(SoundAlerts, "_sleep", lambda self, s: None):
            alerts.changed()
            end = time.monotonic() + 8
            while time.monotonic() < end and not until():
                time.sleep(0.01)
            try:
                return until(), alerts.running(), alerts.error
            finally:
                alerts.m.config["settings"]["sound_alerts"]["on"] = False
                alerts.stop()

    def test_a_microphone_that_fails_while_read_is_tried_again_not_given_up_on(self):
        opened = []

        class Mic:
            name, id = "Fake", "fake"

            def open(self):
                return self

            def __enter__(self):
                opened.append(1)
                return self

            def __exit__(self, *exc):
                return False

            def record(self, frames):
                if len(opened) == 1:
                    raise OSError("unplugged")
                time.sleep(0.002)
                return np.zeros(frames, dtype=np.float32)

            def still_right(self):
                return True

        alerts = SoundAlerts(manager(), scorer=lambda: (lambda wave: np.zeros(len(NAMES), np.float32)),
                             opener=lambda source: Mic())
        got, running, error = self._run(alerts, lambda: len(opened) >= 2 and alerts.listening)
        self.assertTrue(got)
        self.assertTrue(running)
        self.assertEqual(error, "")

    def test_a_model_that_fails_while_scoring_does_not_end_the_thread(self):
        calls = []

        def scorer_factory():
            def scores(wave):
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("model broke")
                return np.zeros(len(NAMES), np.float32)
            return scores

        class Mic:
            name, id = "Fake", "fake"

            def open(self):
                return self

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def record(self, frames):
                time.sleep(0.001)
                return np.full(frames, 0.05, dtype=np.float32)

            def still_right(self):
                return True

        alerts = SoundAlerts(manager(), scorer=scorer_factory, opener=lambda source: Mic())
        got, running, _ = self._run(alerts, lambda: len(calls) >= 3)
        self.assertTrue(got)
        self.assertTrue(running)


if __name__ == "__main__":
    unittest.main()
