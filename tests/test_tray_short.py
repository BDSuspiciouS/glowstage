"""The tray menu is short: what runs now (with its Stop) and the everyday things on top, the rest under More."""
import time
import unittest
from types import SimpleNamespace

from pystray import Menu

from glowstage.tray import Tray
from tests.test_tray_menu import Groups

OLD_TOP_LEVEL = [
    "Open Glowstage", "All lights on", "All lights off", "Brightness", "Lights", "Start the light show", "Presets",
    "Color && looks", "Pause automatic looks", "Undo", "Restart Glowstage", "Quit",
]
EVERYDAY = ["Open Glowstage", "All lights on", "All lights off", "Lights", "Presets", "Timers", "Start the light show",
            "Brightness", "More", "Undo", "Quit"]
MORE = ["Color && looks", "Pause automatic looks", "Restart Glowstage"]     # (Busy: only with a light chosen for it)
TIMERS = ["Focus timer", "Countdown", "Breathe", "Sleep timer"]


class Calls:
    """Stands in for the app: what the entries of the menu ask it to do."""
    def __init__(self):
        self.said = []

    def show_window(self):
        self.said.append("show")

    def restart(self):
        self.said.append("restart")

    def quit(self):
        self.said.append("quit")


class Short(Groups):
    def setUp(self):
        super().setUp()
        self.m.config["presets"].append({"name": "Night", "all": {"mode": "color", "color": "#101030"}})
        self.app = Calls()

    def tray(self):
        tray = Tray.__new__(Tray)           # (never a real icon)
        tray.app = SimpleNamespace(manager=self.m, config=self.m.config, show_window=self.app.show_window, show_window_soon=self.app.show_window,
                                   restart=self.app.restart, quit=self.app.quit)
        return tray

    def top(self):
        return list(self.tray()._items())

    @staticmethod
    def names(items):
        return [str(i.text) for i in items if i is not Menu.SEPARATOR and getattr(i, "text", None) and i.visible]

    def more(self):
        item = next(i for i in self.top() if getattr(i, "text", None) == "More")
        return list(item.submenu.items)

    def timers(self):
        item = next(i for i in self.top() if getattr(i, "text", None) == "Timers")
        return list(item.submenu.items)

    def find(self, text):
        for i in self.top() + self.more():
            if getattr(i, "text", None) == text:
                return i
        raise AssertionError(f"no entry {text!r}")

    def test_the_top_level_is_short_with_nothing_running(self):
        names = self.names(self.top())
        self.assertLessEqual(len(names), 11, names)
        self.assertEqual(names, EVERYDAY)                # (Redo shows only after an Undo)

    def test_more_keeps_the_rest_in_order(self):
        self.assertEqual(self.names(self.more()), MORE)

    def test_quit_is_last_after_a_separator(self):
        items = self.top()
        self.assertEqual(items[-1].text, "Quit")
        self.assertIs(items[-2], Menu.SEPARATOR)
        running = self.running()                # (also with everything running)
        self.assertEqual(self.top()[-1].text, "Quit")
        self.assertIs(self.top()[-2], Menu.SEPARATOR)
        del running

    def test_every_old_entry_is_still_reachable(self):
        reachable = self.names(self.top()) + self.names(self.more())
        for text in OLD_TOP_LEVEL:
            self.assertIn(text, reachable)

    def test_the_actions_are_the_same(self):
        self.find("Open Glowstage")(None)
        self.find("Restart Glowstage")(None)
        self.find("Quit")(None)
        self.assertEqual(self.app.said, ["show", "restart", "quit"])
        self.find("All lights off")(None)
        self.assertFalse(self.m.any_on())
        self.find("All lights on")(None)
        self.assertTrue(self.m.any_on())
        next(s for s in self.find("Brightness").submenu.items if s.text == "25%")(None)
        self.assertEqual(self.m.brightness_on(), (25,))
        next(s for s in self.find("Lights").submenu.items if s.text == "In your PC")(None)
        self.assertFalse(self.on("desk"))
        self.assertTrue(self.m.can_undo())
        next(i for i in self.top() if str(i.text).startswith("Undo"))(None)
        self.assertTrue(self.on("desk"))
        # (a long list is grouped: the preset is in its group's submenu)
        flat = [x for s in self.find("Presets").submenu.items for x in (s.submenu.items if s.submenu else [s])]
        next(s for s in flat if s.text == "Night")(None)
        self.assertEqual(self.m.config["settings"]["active_preset"], "Night")

    def test_the_light_show_entry_flips_with_the_show(self):
        calls = []
        self.m.toggle_show = lambda: calls.append("toggle")
        self.m.show_running = lambda: False
        self.assertIn("Start the light show", self.names(self.top()))
        self.assertNotIn("Stop the light show", self.names(self.top()))
        self.find("Start the light show")(None)
        self.m.show_running = lambda: True
        self.assertNotIn("Start the light show", self.names(self.top()))
        self.find("Stop the light show")(None)
        self.assertEqual(calls, ["toggle", "toggle"])

    def running(self):
        """Everything that can run, with what its Stop does recorded."""
        stops = []
        m = self.m
        m.show_running = lambda: True
        m.toggle_show = lambda: stops.append("show")
        m.focus = SimpleNamespace(active=True, cancel=lambda: stops.append("focus"))
        m.breathe = SimpleNamespace(active=True, cancel=lambda: stops.append("breathe"), last=m.breathe.last)
        m.cycle = SimpleNamespace(active=True, cancel=lambda: stops.append("cycle"))
        m.wallpaper = SimpleNamespace(active=True, cancel=lambda: stops.append("wallpaper"))
        real = m.countdown
        m.countdown = SimpleNamespace(listed=lambda: [(1, "Tea", True, 0.0)], signature=real.signature,
                                      describe=real.describe, start=real.start,
                                      cancel=lambda number: stops.append("done"))
        m.automations = SimpleNamespace(paused_until=lambda: time.time() + 3600,
                                        resume=lambda: stops.append("resume"))
        m.sleep = SimpleNamespace(active=True, until=time.time() + 1800, cancel=lambda: stops.append("sleep"))
        return stops

    def test_stop_entries_only_while_their_thing_runs(self):
        names = self.names(self.top())
        for text in ("Done with Tea", "Stop the light show", "Stop focus timer", "Stop breathing exercise",
                     "Stop presets in turn", "Stop following my wallpaper"):
            self.assertNotIn(text, names)
        self.assertFalse([n for n in names if n.startswith("Automatic looks paused")])
        stops = self.running()
        top = self.top()
        names = self.names(top)
        self.assertEqual(names[0], "Open Glowstage")
        self.assertEqual(names[1:5], ["Done with Tea", "Stop the light show", "Stop focus timer", "Stop breathing exercise"])
        self.assertTrue(names[5].startswith("Stop sleep timer (off at "))
        self.assertEqual(names[6:8], ["Stop presets in turn", "Stop following my wallpaper"])
        self.assertTrue(names[8].startswith("Automatic looks paused until "))
        self.assertTrue(names[8].endswith(": resume"))
        for text in names[1:9]:
            next(i for i in top if str(i.text) == text)(None)
        self.assertEqual(stops, ["done", "show", "focus", "breathe", "sleep", "cycle", "wallpaper", "resume"])

    def test_the_starts_leave_the_menu_while_they_run(self):
        self.assertEqual(self.names(self.timers()), TIMERS)
        self.running()
        self.assertEqual(self.names(self.timers()), ["Countdown"])
        self.assertNotIn("Pause automatic looks", self.names(self.more()))
        self.assertNotIn("Start the light show", self.names(self.top()))

    def test_a_stop_runs_as_the_tray(self):
        seen = []
        m = self.m
        m.focus = SimpleNamespace(active=True, cancel=lambda: seen.append(getattr(m._cause, "text", "")))
        self.find("Stop focus timer")(None)
        self.assertEqual(seen, ["Tray"])


if __name__ == "__main__":
    unittest.main()
