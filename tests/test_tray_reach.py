"""What the menu by the clock reaches without the window: each light and group with a tick, the timers in one place,
a Stop on top for whatever runs, Undo that says what it takes back, and a menu that is built when it opens.

Never a real icon: the menu objects, and the icon's handlers with a stand-in for what Windows would show."""
import inspect
import re
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from pystray import Menu
from pystray._util import win32

from glowstage.countdown import Countdown
from glowstage.tray import SINGLE_LIGHTS, UNDO_WORDS, Tray, _units
from tests.test_tray_menu import Groups
from tests.test_undo import FakeLight

APP = (Path(__file__).resolve().parent.parent / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")


class Reach(Groups):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.m.countdown.stop)

    def tray(self):
        tray = Tray.__new__(Tray)           # (never a real icon)
        tray.app = SimpleNamespace(manager=self.m, show_window_soon=lambda: None)
        return tray

    def top(self):
        return list(self.tray()._items())

    @staticmethod
    def texts(items):
        return ["|" if i is Menu.SEPARATOR else str(i.text) for i in items if i is Menu.SEPARATOR or i.visible]

    def item(self, *path):
        items = self.top()
        for k, text in enumerate(path):
            found = next((i for i in items if str(i.text) == text), None)
            self.assertIsNotNone(found, f"{text!r} not in {self.texts(items)}")
            items = list(found.submenu.items) if k < len(path) - 1 else items
        return found

    def lights(self):
        return {str(i.text): i for i in self.item("Lights").submenu.items}


class Lights(Reach):
    def test_each_light_by_name_with_a_tick_when_it_is_on(self):
        self.m.update(["lamp"], {"on": False})
        menu = self.lights()
        self.assertEqual([menu[n].checked for n in ("desk", "lamp", "tower")], [True, False, True])
        self.assertEqual((menu["In your PC"].checked, menu["In your room"].checked), (True, False))

    def test_a_single_light_switches_over_as_on_home_without_a_step_of_undo(self):
        self.lights()["desk"](None)
        self.assertFalse(self.on("desk"))
        self.assertTrue(self.on("tower"))
        self.assertFalse(self.m.can_undo())              # (Home: one light's own switch is no step)
        self.lights()["desk"](None)
        self.assertTrue(self.on("desk"))

    def test_a_single_light_you_leave_alone_still_switches(self):
        self.m.set_locked("desk", True)
        self.lights()["desk"](None)
        self.assertFalse(self.on("desk"))

    def test_a_side_switches_over_with_the_words_home_uses(self):
        self.lights()["In your PC"](None)
        self.assertEqual((self.on("desk"), self.on("tower"), self.on("lamp")), (False, False, True))
        self.assertEqual(self.m.undo_history()["steps"][0]["what"],
                         self.m.describe_change(["desk", "tower"], {"on": False}))
        self.lights()["In your PC"](None)
        self.assertTrue(self.on("desk") and self.on("tower"))

    def test_a_side_of_one_light_is_no_step_as_on_home(self):
        self.lights()["In your room"](None)
        self.assertFalse(self.on("lamp"))
        self.assertFalse(self.m.can_undo())

    def test_own_groups_say_the_same_for_undo_as_home(self):
        self.m.create_group("Bed & desk", ["desk", "lamp"])
        self.lights()["Bed && desk"](None)
        self.assertEqual(self.m.undo_history()["steps"][0]["what"], "Bed & desk off")

    def test_hidden_lights_are_not_listed(self):
        self.m.set_hidden("tower", True)
        self.assertNotIn("tower", self.lights())

    def test_a_light_that_does_not_answer_or_is_not_paired_is_greyed_out(self):
        self.m.devices["desk"].online = False
        self.m.devices["lamp"].paired = False
        menu = self.lights()
        for name in ("desk", "lamp"):
            self.assertFalse(menu[name].enabled, name)
            self.assertFalse(menu[name].checked, name)
        self.assertTrue(menu["tower"].enabled)

    def test_an_ampersand_in_a_light_is_doubled(self):
        self.m.devices["desk"].name = "Desk & shelf"
        self.assertIn("Desk && shelf", self.lights())

    def test_more_than_sixteen_lights_leaves_the_single_ones_out(self):
        for i in range(SINGLE_LIGHTS - 3):
            self.m._register(FakeLight(f"bulb{i:02d}"))
        self.assertEqual(len(self.texts(self.item("Lights").submenu.items)), SINGLE_LIGHTS + 3)
        self.m._register(FakeLight("one-more"))
        self.assertEqual(self.texts(self.item("Lights").submenu.items), ["In your PC", "In your room"])

    def test_no_lights_no_entry(self):
        for i in ("desk", "lamp", "tower"):
            self.m.set_hidden(i, True)
        self.assertNotIn("Lights", self.texts(self.top()))


class Timers(Reach):
    def test_the_names_and_order_are_those_of_home(self):
        block = APP[APP.index("const TIMERS = ["):APP.index("function timersRunning")]
        names = re.findall(r'name: "([^"]+)"', block)
        self.assertEqual(self.texts(self.item("Timers").submenu.items), names)

    def test_the_sleep_timer_has_its_stop_on_top(self):
        self.item("Timers", "Sleep timer").submenu.items[0](None)
        texts = self.texts(self.top())
        off = time.strftime("%H:%M", time.localtime(self.m.sleep.until))
        self.assertEqual(texts[1], f"Stop sleep timer (off at {off})")
        self.assertNotIn("Sleep timer", self.texts(self.item("Timers").submenu.items))
        self.top()[1](None)
        self.assertFalse(self.m.sleep.active)

    def test_a_countdown_without_a_name_and_a_second_one(self):
        self.m.countdown.start(5)
        self.assertTrue(self.texts(self.top())[1].startswith("Stop countdown of 5 min (until "))
        self.item("Timers", "Countdown").submenu.items[1](None)
        self.assertEqual(len(self.m.countdown.signature()), 2)

    def test_the_countdowns_are_listed_without_their_lock(self):
        self.m.countdown.start(5, "Tea")
        taken, release = threading.Event(), threading.Event()

        def hold():
            with self.m.countdown._lock:
                taken.set()
                release.wait(5)
        holder = threading.Thread(target=hold)
        holder.start()
        taken.wait(5)
        try:
            started = time.monotonic()
            self.assertTrue(self.texts(self.top())[1].startswith("Stop Tea (until "))
            self.assertLess(time.monotonic() - started, 2)
        finally:
            release.set()
            holder.join()
        self.assertNotIn("_lock", inspect.getsource(Countdown.listed))


class UndoWords(Reach):
    def texts_of(self, verb):
        return [t for t in self.texts(self.top()) if t == verb or t.startswith(verb + " ")]

    def test_undo_and_redo_say_what_they_take_back(self):
        self.m._undo = None
        self.assertEqual(self.texts_of("Undo"), ["Undo"])
        self.m.remember("Preset Focus")
        self.m.set_power_all(False)
        self.assertEqual(self.texts_of("Undo"), ["Undo Preset Focus"])
        self.item("Undo Preset Focus")(None)
        self.assertEqual(self.texts_of("Redo"), ["Redo Preset Focus"])

    def test_a_step_without_words(self):
        self.m.remember()
        self.m.set_power_all(False)
        self.assertEqual(self.texts_of("Undo"), ["Undo"])

    def test_long_names_are_cut_and_ampersands_doubled(self):
        self.m.remember("Preset Rock & Roll " + "x" * 60)
        self.m.set_power_all(False)
        (text,) = self.texts_of("Undo")
        self.assertTrue(text.startswith("Undo Preset Rock && Roll x"), text)
        self.assertTrue(text.endswith("\u2026"), text)
        self.assertLessEqual(_units(text.replace("&&", "&")), len("Undo ") + UNDO_WORDS)


class BuiltWhenItOpens(Reach):
    def icon(self):
        built, shown = [], []
        tray = self.tray()
        tray._menu_open, tray._building = False, threading.Lock()
        tray.icon = SimpleNamespace(update_menu=lambda: built.append(self.texts(tray._items())),
                                    _message_handlers={win32.WM_NOTIFY: lambda w, l: shown.append((l, len(built)))})
        tray._fresh_when_opened()
        self.tray_made = tray
        return tray.icon._message_handlers[win32.WM_NOTIFY], built, shown

    def test_a_right_click_builds_first_then_shows(self):
        notify, built, shown = self.icon()
        notify(0, win32.WM_RBUTTONUP)
        self.assertEqual(shown, [(win32.WM_RBUTTONUP, 1)])
        notify(0, win32.WM_LBUTTONUP)
        self.assertEqual(len(built), 1)                  # (a left click opens the window: nothing to build)

    def test_it_never_waits_for_the_manager(self):
        notify, built, shown = self.icon()
        taken, release = threading.Event(), threading.Event()

        def hold():
            with self.m.lock:
                taken.set()
                release.wait(5)
        holder = threading.Thread(target=hold)
        holder.start()
        taken.wait(5)
        try:
            notify(0, win32.WM_RBUTTONUP)
        finally:
            release.set()
            holder.join()
        self.assertEqual((built, shown), ([], [(win32.WM_RBUTTONUP, 0)]))     # (the menu from before opens)

    def test_a_change_while_it_is_open_leaves_the_menu_on_screen_alone(self):
        """Building one destroys the menu Windows is showing."""
        notify, built, shown = self.icon()
        tray, handlers = self.tray_made, self.tray_made.icon._message_handlers
        while_open = []
        handlers[win32.WM_NOTIFY] = lambda w, l: (tray.refresh(), while_open.append(len(built)))
        tray._fresh_when_opened()
        handlers[win32.WM_NOTIFY](0, win32.WM_RBUTTONUP)
        self.assertEqual(while_open, [1])                # (the one built for this click, and no other)
        tray.refresh()
        self.assertEqual(len(built), 2)

    def test_it_skips_a_build_while_another_thread_makes_one(self):
        notify, built, shown = self.icon()
        with self.tray_made._building:
            notify(0, win32.WM_RBUTTONUP)
        self.assertEqual((built, shown), ([], [(win32.WM_RBUTTONUP, 0)]))
        self.assertTrue(self.tray_made._building.acquire(blocking=False))

    def test_another_pystray_without_that_handler_still_starts(self):
        tray = self.tray()
        tray.icon = SimpleNamespace(update_menu=lambda: None)
        with self.assertLogs("glowstage.tray", "WARNING"):
            tray._fresh_when_opened()

    def test_the_real_icon_has_the_handler(self):
        tray = Tray(SimpleNamespace(manager=self.m))     # (made, never run: no icon by the clock)
        KEEP.append(tray)
        self.assertEqual(tray.icon._message_handlers[win32.WM_NOTIFY].__name__, "on_notify")


KEEP: list = []      # (pystray names its window class after id(icon): a collected one's class would be found again)


if __name__ == "__main__":
    unittest.main()
