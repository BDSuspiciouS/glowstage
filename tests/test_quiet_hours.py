"""Quiet hours (quiet.py): in a time window what flashes the lights by itself stays dark. The clock is
a number we hand in; the lights are fakes with recording workers; nothing touches Windows or a port."""

import datetime
import unittest

from glowstage import commandline
from glowstage.commandline import Command
from glowstage.quiet import DEFAULT, QuietHours, clean
from glowstage.remote import Remote
from glowstage.sound_alerts import KINDS, SoundAlerts
from tests.test_attention import Setup


def at(hour, minute=0, day=28):
    return datetime.datetime(2026, 11, day, hour, minute)


class Window(unittest.TestCase):
    def setUp(self):
        self.q = QuietHours(self)         # (only config is looked at: the test is its own manager)
        self.config = {"settings": {}}
        self.night = type("N", (), {"settings": {"on": False, "from": "22:00", "to": "06:00"}})()

    def on(self, **kw):
        self.config["settings"]["quiet_hours"] = {**DEFAULT, "on": True, **kw}

    def test_off_until_switched_on(self):
        self.assertFalse(self.q.active(at(2)))
        self.assertFalse(self.q.holds("program", at(2)))

    def test_over_midnight_and_the_edges(self):
        self.on()
        for t, inside in ((at(22, 59), False), (at(23), True), (at(23, 59), True), (at(0), True), (at(3), True),
                          (at(6, 59), True), (at(7), False), (at(12), False)):
            self.assertEqual(self.q.active(t), inside, t)

    def test_within_a_day(self):
        self.on(**{"from": "13:00", "to": "15:30"})
        self.assertTrue(self.q.active(at(13)))
        self.assertTrue(self.q.active(at(15, 29)))
        self.assertFalse(self.q.active(at(15, 30)))
        self.assertFalse(self.q.active(at(9)))

    def test_it_ends_at_the_morning_time(self):
        self.on()
        self.assertEqual(self.q.until(at(23, 30)), at(7, day=29))
        self.assertEqual(self.q.until(at(3)), at(7))

    def test_the_clock_is_injected(self):
        self.on()
        now = [at(12)]
        q = QuietHours(self, clock=lambda: now[0])
        self.assertFalse(q.active())
        now[0] = at(1)
        self.assertTrue(q.active())

    def test_same_hours_as_the_night_limit(self):
        self.on(same_as_night=True)
        self.night.settings["on"] = True
        self.assertEqual(self.q.hours(), ("22:00", "06:00"))
        self.assertTrue(self.q.active(at(22, 30)))        # (inside the night limit's window, not the own one)
        self.assertFalse(self.q.active(at(6, 30)))
        self.night.settings["on"] = False                  # (the night limit is off: the own times count)
        self.assertEqual(self.q.hours(), ("23:00", "07:00"))
        self.assertFalse(self.q.active(at(22, 30)))
        self.assertTrue(self.q.active(at(6, 30)))

    def test_not_following_the_night_limit_unless_asked(self):
        self.on()
        self.night.settings["on"] = True
        self.assertEqual(self.q.hours(), ("23:00", "07:00"))

    def test_the_summary_and_the_tooltip(self):
        self.assertEqual(self.q.summary(), "off")
        self.on()
        self.config["settings"]["quiet_hours"]["from"] = "99"      # (damaged: the default hours)
        self.assertEqual(self.q.hours(), ("23:00", "07:00"))
        q = QuietHours(self, clock=lambda: at(1))
        self.assertEqual(q.tip(), "Quiet hours until 07:00")
        self.assertIn("quiet now", q.summary())
        q = QuietHours(self, clock=lambda: at(12))
        self.assertEqual(q.tip(), "")
        self.assertIn("not now", q.summary())


class Cleaning(unittest.TestCase):
    def test_nothing_or_junk_is_the_default(self):
        for raw in (None, "x", 5, [], {}):
            self.assertEqual(clean(raw), DEFAULT)

    def test_each_field_is_checked(self):
        s = clean({"on": "yes", "from": "25:00", "to": "7:00", "baby": "no", "scripts": 1, "same_as_night": "true", "extra": 1})
        self.assertEqual(s, DEFAULT)
        self.assertEqual(clean({"on": True, "baby": False, "scripts": True, "same_as_night": True, "from": "22:15", "to": "06:45"}),
                         {"on": True, "from": "22:15", "to": "06:45", "baby": False, "scripts": True, "same_as_night": True})

    def test_the_same_time_twice_is_the_default_hours(self):
        s = clean({"on": True, "from": "08:00", "to": "08:00"})
        self.assertEqual((s["from"], s["to"], s["on"]), ("23:00", "07:00", True))


class WithLights(Setup):
    """Attention, sound alerts, the command line and the phone, with the clock in our hand."""

    def setUp(self):
        super().setUp()
        self.att._ensure_thread = lambda: None
        self.now = at(12)
        self.m.quiet = QuietHours(self.m, clock=lambda: self.now)
        self.calls = []
        real = self.att.notify
        self.att.notify = lambda *a, **k: self.calls.append(a) or real(*a, **k)
        self.sound = SoundAlerts(self.m)
        self.m.soundalerts = self.sound

    def quiet(self, **kw):
        self.m.config["settings"]["quiet_hours"] = {**DEFAULT, "on": True, **kw}

    def night(self):
        self.now = at(2)

    # ---- program pulses ---------------------------------------------------------------------------

    def test_a_programs_pulse_by_day_and_not_at_night(self):
        self.quiet()
        self.assertTrue(self.flash(101, 100.0))
        self.att.release()
        self.att.gate.forget()
        self.night()
        self.assertFalse(self.flash(101, 200.0))
        self.assertEqual(self.att.painted, frozenset())
        self.assertEqual(self.rec["a"].sent[-1][0], self.m.states["a"])       # (given back after the first, nothing after)
        n = len(self.rec["a"].sent)
        self.assertFalse(self.flash(105, 201.0))
        self.assertEqual(len(self.rec["a"].sent), n)

    def test_switched_off_a_program_still_pulses_at_night(self):
        self.night()
        self.assertTrue(self.flash(101, 100.0))

    def test_what_was_held_back_is_not_shown_later(self):
        self.quiet()
        self.night()
        self.assertFalse(self.flash(101, 100.0))
        self.now = at(8)
        self.att.tick(100.0 + 30)
        self.assertEqual(self.att.painted, frozenset())
        self.assertFalse(self.att.active())

    # ---- sound alerts ------------------------------------------------------------------------------

    def test_sound_alerts_except_the_alarm_stay_dark(self):
        self.quiet()
        self.night()
        for kind in KINDS:
            self.calls.clear()
            shown = self.sound.alert(kind.key)
            if kind.key == "alarm":
                self.assertGreater(shown, 0, kind.key)
                self.assertEqual(len(self.calls), 1)
                self.att.release()
            elif kind.key == "baby":
                self.assertGreater(shown, 0, "baby (shown by default)")
                self.att.release()
            else:
                self.assertEqual(shown, 0, kind.key)
                self.assertEqual(self.calls, [], kind.key)

    def test_the_baby_can_be_held_back_too(self):
        self.quiet(baby=False)
        self.night()
        self.assertEqual(self.sound.alert("baby"), 0)
        self.assertGreater(self.sound.alert("alarm"), 0)

    def test_by_day_every_sound_shows(self):
        self.quiet()
        for kind in KINDS:
            self.assertGreater(self.sound.alert(kind.key), 0, kind.key)
            self.att.release()

    def test_quiet_hours_off_every_sound_shows_at_night(self):
        self.night()
        for kind in KINDS:
            self.assertGreater(self.sound.alert(kind.key), 0, kind.key)
            self.att.release()

    def test_a_held_back_sound_is_still_remembered_as_heard(self):
        self.quiet()
        self.night()
        self.sound.alert("doorbell")
        self.assertEqual(self.sound.last[0], "doorbell")

    def test_the_test_button_always_shows(self):
        self.quiet()
        self.night()
        self.assertGreater(self.sound.test("doorbell"), 0)

    # ---- scripts and Home Assistant ----------------------------------------------------------------

    def test_a_script_flash_works_at_night_by_default(self):
        self.quiet()
        self.night()
        commandline.run(self.m, Command(flash="#00e05a"))
        self.assertEqual(len(self.calls), 1)

    def test_a_script_flash_is_held_back_when_asked(self):
        self.quiet(scripts=True)
        self.night()
        commandline.run(self.m, Command(flash="#00e05a"))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.att.active())

    def test_a_script_flash_by_day_works_even_when_asked(self):
        self.quiet(scripts=True)
        commandline.run(self.m, Command(flash="#00e05a"))
        self.assertEqual(len(self.calls), 1)

    def test_the_link_for_home_assistant(self):
        r = Remote(self.m, self.m.config, host="127.0.0.1")
        self.quiet()
        self.night()
        self.assertEqual(r.link(["flash", "00e05a"])[0], 200)
        self.att.release()
        self.quiet(scripts=True)
        code, body = r.link(["flash", "00e05a"])
        self.assertEqual((code, body["ok"]), (409, False))
        self.assertIn("Quiet hours", body["error"])
        self.now = at(12)
        self.assertEqual(r.link(["flash", "00e05a"])[0], 200)

    # ---- the phone's Find me -----------------------------------------------------------------------

    def test_find_me_always_works(self):
        r = Remote(self.m, self.m.config, host="127.0.0.1")
        self.quiet(scripts=True, baby=False)
        self.night()
        r._find_me()
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.att.active())

    def test_the_holds_by_source(self):
        self.quiet(scripts=True, baby=False)
        q = self.m.quiet
        for source, held in (("program", True), ("script", True), ("sound:doorbell", True), ("sound:baby", True),
                             ("sound:alarm", False), ("", False), ("find", False)):
            self.assertEqual(q.holds(source, at(2)), held, source)
            self.assertFalse(q.holds(source, at(12)), source)


class InTheReports(Setup):
    def test_the_tray_the_report_and_the_window(self):
        from glowstage import tray
        self.m.quiet = QuietHours(self.m, clock=lambda: at(2))
        self.assertNotIn("Quiet hours until 07:00", tray.tray_lines(self.m))
        self.m.config["settings"]["quiet_hours"] = {**DEFAULT, "on": True}
        self.assertIn("Quiet hours until 07:00", tray.tray_lines(self.m))
        d = self.m.quiet.describe()
        self.assertTrue(d["active"])
        self.assertEqual(d["hours"], ["23:00", "07:00"])
        self.m.quiet = QuietHours(self.m, clock=lambda: at(12))
        self.assertNotIn("Quiet hours until 07:00", tray.tray_lines(self.m))

    def test_configure_checks_and_saves(self):
        q = self.m.quiet
        q.configure(True, "22:00", "06:30", False, True, False)
        self.assertEqual(self.m.config["settings"]["quiet_hours"],
                         {"on": True, "from": "22:00", "to": "06:30", "baby": False, "scripts": True, "same_as_night": False})
        for bad in (("25:00", "06:00"), ("22:00", "22:00"), ("", "06:00"), ("22:00", None)):
            with self.assertRaises(ValueError):
                q.configure(True, bad[0], bad[1], True, False, False)
        self.assertEqual(q.settings["from"], "22:00")

    def test_the_setting_is_in_the_default_config(self):
        self.assertEqual(self.m.config["settings"]["quiet_hours"], DEFAULT)
        self.assertEqual(DEFAULT, {"on": False, "from": "23:00", "to": "07:00", "baby": True, "scripts": False, "same_as_night": False})


if __name__ == "__main__":
    unittest.main()
