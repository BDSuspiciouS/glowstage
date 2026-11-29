import time
import unittest
from types import SimpleNamespace as NS

from glowstage.state import LightState
from glowstage.tray import TIP_MAX, tooltip, tray_lines, tray_title


def light(**kw):
    st = LightState()
    st.on, st.brightness = True, 80
    for k, v in kw.items():
        setattr(st, k, v)
    return st


def manager(active=None, paused=0.0, focus=None, sleep_until=0.0, night=None, offline=(), openrgb="connected"):
    devices = {i: NS(online=i not in offline) for i in ("a", "b", "c")}
    return NS(
        automations=NS(active=active, paused_until=lambda: paused),
        focus=NS(active=focus is not None, describe=lambda: focus),
        sleep=NS(active=sleep_until > 0, until=sleep_until),
        night=NS(applied=night),
        openrgb=NS(status=openrgb),
        devices=devices,
        visible_ids=lambda: list(devices),
    )


class Title(unittest.TestCase):
    def test_one_look_on_all(self):
        states = {"a": light(mode="effect", effect="rainbow"), "b": light(mode="effect", effect="rainbow")}
        self.assertTrue(tray_title(states).endswith("Rainbow wave · 2 of 2 lights on"))

    def test_mixed_looks_say_only_how_many(self):
        states = {"a": light(mode="effect", effect="rainbow"), "b": light(mode="effect", effect="candle"),
                  "c": light(on=False)}
        self.assertTrue(tray_title(states).endswith("— 2 of 3 lights on"))
        states = {"a": light(mode="effect", effect="rainbow"), "b": light(mode="color", color="#ff0000")}
        self.assertTrue(tray_title(states).endswith("— 2 of 2 lights on"))


class Lines(unittest.TestCase):
    def test_nothing_going_on(self):
        self.assertEqual(tray_lines(manager()), [])

    def test_a_windows_prompt_for_openrgb(self):
        self.assertEqual(tray_lines(manager(openrgb="asking", offline=("a",))),
                         ["PC lights wait for your Yes on a Windows prompt", "1 light not answering"])
        self.assertEqual(tray_lines(manager(openrgb="launching")), [])

    def test_what_holds_the_lights(self):
        at = time.mktime((2026, 11, 29, 21, 30, 0, 0, 0, -1))
        lines = tray_lines(manager(active="cs2", paused=0.0, focus={"phase": "work", "at": at},
                                   sleep_until=at, night=30, offline=("b",)))
        self.assertEqual(lines, ["CS2 look", "Focus until 21:30", "Sleep timer: lights off at 21:30",
                                 "Night limit: at most 30%", "1 light not answering"])

    def test_a_break_your_app_and_paused(self):
        at = time.mktime((2026, 11, 29, 8, 5, 0, 0, 0, -1))
        lines = tray_lines(manager(active="app:obs64.exe", paused=at, focus={"phase": "rest", "at": at},
                                   offline=("a", "c")))
        self.assertEqual(lines, ["Your look for obs64.exe", "Automatic looks paused until 08:05",
                                 "Break until 08:05", "2 lights not answering"])

    def test_live_and_a_call(self):
        self.assertEqual(tray_lines(manager(active="live")), ["You're live: your on air look"])
        self.assertEqual(tray_lines(manager(active="call")), ["In a call: your call look"])


class Tip(unittest.TestCase):
    def test_lines_under_the_title(self):
        self.assertEqual(tooltip("Glowstage — lights off", ["Night limit: at most 30%"]),
                         "Glowstage — lights off\nNight limit: at most 30%")

    def test_never_longer_than_windows_shows(self):
        tip = tooltip("Glowstage — Rainbow · 12 of 14 lights on", ["x" * 50, "y" * 50, "z" * 50])
        self.assertLessEqual(len(tip), TIP_MAX)
        self.assertEqual(tip.count("\n"), 1)            # (a line that doesn't fit is left out, not cut)
        self.assertEqual(len(tooltip("t" * 300, [])), TIP_MAX)


if __name__ == "__main__":
    unittest.main()
