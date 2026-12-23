"""Why did my lights change? also tells pulses and signals: a program's pulse, a pulse asked for from outside, Find me,
a countdown ringing, a break reminder, a sound alert, the internet-down light and the muted microphone. They are
entries that are not a change you can undo: marked with a kind, no Undo or Redo step, nothing saved, one entry per
event, and Undo works exactly as before. The lights and Windows are stand-ins."""
import threading
import time
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import commandline
from glowstage.api import Api
from glowstage.attention import Attention
from glowstage.config import Config
from glowstage.countdown import Countdown
from glowstage.manager import CHANGE_LOG, PULSE_FRESH, PULSE_KEEP, PULSE_MERGE, DeviceManager
from glowstage.micmute import Microphone, MicMute
from glowstage.netwatch import DOWN_AFTER, NLM_IPV4_INTERNET, NetWatch
from glowstage.remote import Remote
from glowstage.state import LightState
from tests import test_lock_keys as lk
from tests.test_micmute import FakeEndpoints

ALIVE = type("Alive", (), {"is_alive": lambda self: True})()
UI = Path(__file__).parent.parent / "glowstage" / "ui"
T0, W0 = 5_000.0, 1_700_000_000.0
UP, DOWN = NLM_IPV4_INTERNET, 0x10


class Hook:
    def __init__(self):
        self.callback = None

    def start(self):
        return True

    def stop(self):
        pass

    def running(self):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.sent = []
        for dev_id, name in (("desk", "Desk strip"), ("lamp", "Lamp")):
            dev = lk.Keyboard(dev_id, "wled", 10)
            dev.name, dev.fades = name, True
            self.m._register(dev)
            self.m.states[dev_id] = LightState.from_dict({"on": True, "mode": "color", "color": "#0000ff", "brightness": 80})
            self.m.workers[dev_id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append(st))
        self.m.sleep._thread = ALIVE
        self.att = self.m.attention = Attention(self.m, hook=Hook(), full_screen=lambda: None,
                                                programs=lambda hwnd: ("discord.exe", 900), own_pid=1)
        self.m.config["settings"]["attention"] = True
        self.m._changes.clear()

    def tearDown(self):
        self.att.stop()
        self.m.countdown.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def entries(self, kind=None):
        return [c for c in self.m.change_log() if (c.get("kind") == kind if kind else True)]

    def words(self):
        return [(c["what"], c["by"], c.get("kind")) for c in self.m.change_log()]

    def finish(self, start=100.0, step=0.05, seconds=6.0):
        t = start
        while t < start + seconds:
            self.att.tick(t)
            t += step
        return t


class EachSource(Base):
    def test_a_programs_pulse(self):
        self.assertTrue(self.att.flashed("discord.exe", 900, 1, now=100.0))
        self.assertEqual(self.words(), [("Discord wants your attention", "Program flash", "pulse")])
        self.assertEqual(sorted(self.m.change_log()[0]["lights"]), ["Desk strip", "Lamp"])

    def test_a_program_we_have_no_name_for(self):
        self.att.flashed("some_tool.exe", 901, 1, now=100.0)
        self.assertEqual(self.words()[0][0], "Some_tool wants your attention")

    def test_a_program_that_keeps_flashing_is_one_entry_not_one_per_repeat(self):
        for n in range(6):
            self.att.flashed("discord.exe", 900, 1, now=100.0 + 21 * n)      # (the gate lets one through every 20 seconds)
            self.finish(100.0 + 21 * n, seconds=4.0)
        self.assertEqual(len(self.entries("pulse")), 1)

    def test_a_pulse_that_the_gate_or_the_lights_refuse_is_not_told(self):
        self.att.flashed("discord.exe", 900, 1, now=100.0)
        self.finish()
        self.m._changes.clear()
        self.assertFalse(self.att.flashed("discord.exe", 900, 1, now=105.0))       # (the same program within 20 seconds)
        self.m.set_power_all(False)
        self.m._changes.clear()
        self.assertFalse(self.att.flashed("slack.exe", 902, 1, now=200.0))         # (every light is off)
        self.assertEqual(self.m.change_log(), [])

    def test_the_glow_is_not_a_second_entry(self):
        self.m.config["settings"].update(attention_glow=True, attention_glow_light="desk")
        self.att.flashed("discord.exe", 900, 1, now=100.0)
        self.finish(seconds=8.0)
        self.assertEqual(len(self.entries()), 1)

    def test_find_me(self):
        Remote(self.m, self.config, host="127.0.0.1").act({"do": "findme"})
        self.assertEqual(self.words(), [("Find me: the lights pulsed", "Phone", "pulse")])

    def test_a_link_for_home_assistant_is_one_entry_however_many_times(self):
        status, body = Remote(self.m, self.config, host="127.0.0.1").link(["flash", "00e05a", "5"])
        self.assertEqual(status, 200)
        self.assertEqual(self.words(), [("A pulse from a link", "Link or Home Assistant", "pulse")])

    def test_the_command_line(self):
        commandline._flash(self.m, SimpleNamespace(flash="#00e05a", times=3, group=None))
        self.assertEqual(self.words(), [("A pulse from the command line", "Command line", "pulse")])

    def test_a_countdown_rings_once_in_the_list_however_often_it_repeats(self):
        now = [T0]
        c = Countdown(self.m, clock=lambda: now[0], wall=lambda: W0 + now[0] - T0)
        c._thread = ALIVE
        c.start(1, "Tea")
        self.assertEqual(self.m.change_log(), [])                        # (while it runs nothing is told)
        for second in (60, 61, 90, 120, 150, 180, 210):
            now[0] = T0 + second
            c.tick()
        self.assertEqual(self.words(), [("Countdown: Tea is done", "Countdown", "pulse")])
        c.stop()

    def test_two_countdowns_that_end_together_are_one_pulse_and_one_entry(self):
        now = [T0]
        c = Countdown(self.m, clock=lambda: now[0], wall=lambda: W0 + now[0] - T0)
        c._thread = ALIVE
        c.start(1, "Tea")
        c.start(1, "Pizza")
        now[0] = T0 + 60
        c.tick()
        self.assertEqual([w[0] for w in self.words()], ["Countdown: Tea and Pizza are done"])
        c.stop()

    def test_a_break_reminder_and_its_try_it(self):
        self.m.reminders.try_now("stand")
        self.m.reminders.try_now("water")
        self.assertEqual(self.words(), [("Break reminder: drink some water", "Try it in Setup", "pulse"),
                                        ("Break reminder: stand up and move", "Try it in Setup", "pulse")])

    def test_a_reminder_that_is_due(self):
        self.m.reminders._pulse("look")
        self.assertEqual(self.words(), [("Break reminder: look away", "Break reminders", "pulse")])

    def test_a_sound_alert(self):
        self.assertEqual(self.m.soundalerts.alert("doorbell"), 2)
        self.assertEqual(self.words(), [("Sound alert: Doorbell", "Sound alerts", "pulse")])

    def test_no_light_to_show_it_means_no_entry(self):
        self.m.set_power_all(False)
        self.m._changes.clear()
        self.assertEqual(self.m.soundalerts.alert("doorbell"), 0)
        with self.assertRaises(ValueError):
            self.m.reminders.try_now("look")
        self.assertEqual(self.m.change_log(), [])


class Signals(Base):
    def test_the_internet_down_light_tells_its_start_and_its_end_only(self):
        now = [1000.0]
        flags = [UP]
        nw = self.m.netwatch = NetWatch(self.m, connectivity=lambda: flags[0], clock=lambda: now[0], threaded=False)
        self.m.config["settings"].update(net_watch=True, net_watch_light="desk")
        try:
            nw.poll()
            flags[0] = DOWN
            for _ in range(8):                              # (the first looks are inside the 20 seconds: a blip says nothing)
                nw.poll()
                now[0] += 5
            self.assertGreater(now[0] - 1000, DOWN_AFTER)
            nw.poll()
            nw.poll()
            self.assertEqual(self.words(), [("Internet is down: showing it on Desk strip", "Internet watch", "signal")])
            flags[0] = UP
            nw.poll()
            nw.poll()
            self.assertEqual(self.words(), [("Internet is back", "Internet watch", "signal"),
                                            ("Internet is down: showing it on Desk strip", "Internet watch", "signal")])
            self.assertEqual(self.m.change_log()[0]["lights"], ["Desk strip"])
        finally:
            nw.stop()

    def test_a_blip_and_no_light_tell_nothing(self):
        now = [1000.0]
        flags = [DOWN]
        nw = self.m.netwatch = NetWatch(self.m, connectivity=lambda: flags[0], clock=lambda: now[0], threaded=False)
        self.m.config["settings"].update(net_watch=True, net_watch_light="desk")
        try:
            nw.poll()
            now[0] += 5
            flags[0] = UP
            nw.poll()
            self.assertEqual(self.m.change_log(), [])
            self.m.set_power_all(False)             # (a light that is off stays off: nothing is shown, so nothing is told)
            self.m._changes.clear()
            flags[0] = DOWN
            for _ in range(8):
                nw.poll()
                now[0] += 5
            flags[0] = UP
            nw.poll()
            self.assertEqual(self.m.change_log(), [])
        finally:
            nw.stop()

    def test_the_muted_microphone_tells_its_start_and_its_end_not_every_look(self):
        ep = FakeEndpoints()
        mm = self.m.micmute = MicMute(self.m, Microphone(ep), in_call=lambda: False)
        self.m.config["settings"]["mic_mute_light"] = "lamp"
        try:
            for _ in range(3):
                mm.poll()
            self.assertEqual(self.m.change_log(), [])
            ep.state["mic-a"] = True
            for _ in range(5):
                mm.poll()
            self.assertEqual(self.words(), [("Microphone is muted: showing it on Lamp", "Mute", "signal")])
            ep.state["mic-a"] = False
            for _ in range(3):
                mm.poll()
            self.assertEqual(self.words(), [("Microphone is unmuted", "Mute", "signal"),
                                            ("Microphone is muted: showing it on Lamp", "Mute", "signal")])
        finally:
            mm.stop()
            self.m.locks.stop()

    def test_a_mute_nothing_shows_is_not_told(self):
        ep = FakeEndpoints()
        mm = self.m.micmute = MicMute(self.m, Microphone(ep), in_call=lambda: False)
        try:
            ep.state["mic-a"] = True
            mm.poll()
            self.assertEqual(self.m.change_log(), [])
        finally:
            mm.stop()
            self.m.locks.stop()


class NotAChange(Base):
    def setUp(self):
        super().setUp()
        self.m.update(None, {"on": True, "mode": "color", "color": "#101010", "brightness": 50})
        self.m._changes.clear()

    def test_undo_and_redo_never_see_a_pulse(self):
        self.m.remember("Color")
        self.m.update(None, {"color": "#00ff00"})
        before = self.m.undo_history()
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        self.m.note("Internet is down: showing it on Lamp", "Internet watch", ["lamp"], "signal")
        self.assertEqual(self.m.undo_history(), before)               # (no step, whatever the list says)
        self.assertTrue(self.m.can_undo())
        self.assertFalse(self.m.can_redo())
        self.assertTrue(self.m.undo())
        self.assertEqual({st.color for st in self.m.states.values()}, {"#101010"})
        self.assertFalse(self.m.can_undo())                            # (not "to" a pulse: there was nothing before)
        self.assertTrue(self.m.can_redo())
        self.assertTrue(self.m.redo())
        self.assertEqual({st.color for st in self.m.states.values()}, {"#00ff00"})

    def test_a_pulse_does_not_end_redo_or_make_undo_possible_by_itself(self):
        self.m.note("Countdown: Tea is done", "Countdown", None)
        self.assertFalse(self.m.can_undo())
        self.m.remember("Color")
        self.m.update(None, {"color": "#00ff00"})
        self.m.undo()
        self.assertTrue(self.m.can_redo())
        self.m.note("Countdown: Tea is done", "Countdown", None)
        self.assertTrue(self.m.can_redo())

    def test_the_windows_undo_history_has_no_pulse(self):
        api = Api(type("A", (), {"manager": self.m, "config": self.config})())
        self.m.remember("Color")
        self.m.update(None, {"color": "#00ff00"})
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        steps = {"result": self.m.undo_history()}
        self.assertEqual([s["what"] for s in steps["result"]["steps"]], ["Color"])

    def test_nothing_is_saved(self):
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        self.m.config.save_now()
        self.assertNotIn("wants your attention", Path(self.config.path).read_text(encoding="utf-8"))

    def test_the_lights_are_not_touched_by_noting(self):
        looks, sent = self.m.looks(), len(self.sent)
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        self.assertEqual((self.m.looks(), len(self.sent)), (looks, sent))

    def test_real_changes_merge_as_before_around_a_pulse(self):
        with self.m.cause("Phone"):
            self.m.update(None, {"brightness": 20})
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        with self.m.cause("Phone"):
            self.m.update(None, {"brightness": 30})
        self.assertEqual([w[0] for w in self.words()], ["Brightness 30%", "Discord wants your attention", "Brightness 20%"])


class TheList(Base):
    def test_the_same_pulse_again_within_a_minute_is_one_entry_that_moves_up(self):
        with mock.patch("glowstage.manager.time.time", return_value=1000.0):
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
            self.m.note("Slack wants your attention", "Program flash", ["desk"])
        with mock.patch("glowstage.manager.time.time", return_value=1000.0 + PULSE_MERGE - 1):
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
        got = self.m.change_log()
        self.assertEqual([c["what"] for c in got], ["Discord wants your attention", "Slack wants your attention"])
        self.assertEqual(got[0]["at"], 1000.0 + PULSE_MERGE - 1)

    def test_after_a_minute_it_is_a_new_entry(self):
        with mock.patch("glowstage.manager.time.time", return_value=1000.0):
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
        with mock.patch("glowstage.manager.time.time", return_value=1000.0 + PULSE_MERGE + 1):
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
        self.assertEqual(len(self.m.change_log()), 2)

    def test_a_pulse_and_a_signal_with_the_same_words_are_not_one(self):
        self.m.note("Same", "Same", None, "pulse")
        self.m.note("Same", "Same", None, "signal")
        self.assertEqual([c["kind"] for c in self.m.change_log()], ["signal", "pulse"])

    def test_the_entry_says_kind_and_light_names_and_the_others_stay_as_they_were(self):
        self.m.update(None, {"color": "#123456"})
        self.m.note("Discord wants your attention", "Program flash", ["desk", "desk", "gone"])
        pulse, real = self.m.change_log()
        self.assertEqual((pulse["kind"], pulse["lights"]), ("pulse", ["Desk strip"]))
        self.assertEqual(set(real), {"at", "what", "by"})

    def test_many_pulses_cannot_push_the_real_changes_out(self):
        for n in range(10):
            with self.m.cause(f"Cause {n}"):
                self.m.update(None, {"color": f"#0000{n:02x}"})
        for n in range(60):
            self.m.note(f"Pulse {n}", "Program flash", ["desk"])
        got = self.m.change_log()
        self.assertEqual(len([c for c in got if c.get("kind")]), PULSE_KEEP)
        self.assertEqual(len([c for c in got if not c.get("kind")]), 10)
        self.assertEqual(got[0]["what"], "Pulse 59")

    def test_the_whole_list_still_holds_its_cap(self):
        for n in range(CHANGE_LOG + 20):
            with self.m.cause(f"Cause {n}"):
                self.m.update(None, {"color": f"#0000{n:02x}"})
            self.m.note(f"Pulse {n}", "Program flash", ["desk"])
        got = self.m.change_log()
        self.assertEqual(len(got), CHANGE_LOG)
        self.assertEqual(len([c for c in got if c.get("kind")]), PULSE_KEEP)
        self.assertEqual(got[0]["what"], f"Pulse {CHANGE_LOG + 19}")

    def test_an_unknown_kind_is_a_pulse(self):
        self.m.note("Something", "Somebody", None, "weird")
        self.assertEqual(self.m.change_log()[0]["kind"], "pulse")

    def test_a_burst_from_other_threads_while_the_window_changes_lights(self):
        errors = []

        def burst(tag):
            try:
                for n in range(150):
                    self.m.note(f"{tag} {n}", "Program flash", ["desk", "lamp"], "pulse" if n % 2 else "signal")
                    self.m.change_log()
                    self.m.last_change()
            except Exception as e:           # (the test fails below, with the reason)
                errors.append(e)

        threads = [threading.Thread(target=burst, args=(f"T{i}",)) for i in range(4)]
        for t in threads:
            t.start()
        for n in range(60):
            with self.m.cause("Phone"):
                self.m.update(None, {"brightness": 10 + n % 80, "color": f"#00{n:02x}00"})
        for t in threads:
            t.join(10)
        self.assertEqual(errors, [])
        got = self.m.change_log()
        self.assertLessEqual(len(got), CHANGE_LOG)
        self.assertLessEqual(len([c for c in got if c.get("kind")]), PULSE_KEEP)
        self.assertTrue(all(c["what"] and c["by"] for c in got))

    def test_the_words_are_plain_english(self):
        self.att.flashed("discord.exe", 900, 1, now=100.0)
        self.m.reminders.try_now("stand")
        self.m.soundalerts.alert("doorbell")
        for c in self.m.change_log():
            self.assertNotIn("!", c["what"])
            self.assertTrue(c["what"][0].isupper(), c["what"])
            self.assertNotRegex(c["what"], r"[A-Z]{3,}")


class LastChange(Base):
    def setUp(self):
        super().setUp()
        self.m.update(None, {"on": True, "mode": "color", "color": "#101010", "brightness": 50})
        self.m._changes.clear()

    def test_nothing_at_all(self):
        self.assertIsNone(self.m.last_change())

    def test_a_pulse_that_just_happened_is_what_the_person_just_saw(self):
        self.m.update(None, {"color": "#222222"})
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        last = self.m.last_change()
        self.assertEqual((last["what"], last["kind"]), ("Discord wants your attention", "pulse"))

    def test_a_minute_later_the_real_change_is_back(self):
        self.m.update(None, {"color": "#222222"})
        real_at = self.m.last_change()["at"]
        with mock.patch("glowstage.manager.time.time", return_value=real_at + 10):
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
        with mock.patch("glowstage.manager.time.time", return_value=real_at + 10 + PULSE_FRESH - 1):
            self.assertEqual(self.m.last_change()["kind"], "pulse")
        with mock.patch("glowstage.manager.time.time", return_value=real_at + 10 + PULSE_FRESH + 1):
            last = self.m.last_change()
        self.assertEqual((last["what"], last["by"]), ("Color on all lights", "Glowstage itself"))
        self.assertEqual(set(last), {"at", "what", "by"})
        self.assertEqual(self.m.change_log()[0]["kind"], "pulse")      # (the list keeps it)

    def test_a_real_change_after_a_pulse_is_the_last_change_again(self):
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        self.m.update(None, {"color": "#333333"})
        self.assertNotIn("kind", self.m.last_change())

    def test_with_only_pulses_so_far_the_newest_pulse_shows_even_when_old(self):
        with mock.patch("glowstage.manager.time.time", return_value=1000.0):
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
        self.assertEqual(self.m.last_change()["what"], "Discord wants your attention")

    def test_the_phone_and_the_window_get_the_same_line(self):
        self.m.note("Discord wants your attention", "Program flash", ["desk"])
        r = Remote(self.m, self.config, host="127.0.0.1")
        self.assertEqual(r.state()["lastChange"], self.m.last_change())
        self.assertEqual(r.changes()["changes"][0]["kind"], "pulse")
        api = Api(type("A", (), {"manager": self.m, "config": self.config})())
        self.assertEqual(api.change_log()["result"][0]["kind"], "pulse")


class TheWords(unittest.TestCase):
    def test_the_window_labels_them_and_gives_a_way_back_only_to_a_step(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        css = (UI / "style.css").read_text(encoding="utf-8")
        part = app[app.index("/* ===== Why did my lights change?"):app.index("/* ===== end of Why did my lights change?")]
        self.assertIn('"Pulse"', part)
        self.assertIn('"Signal"', part)
        self.assertIn("change-kind", part)
        self.assertIn("c.step ? way(c) : null", part)       # (a pulse or signal never has a step: test_change_steps.py)
        self.assertIn(".change-kind", css)

    def test_the_phone_labels_them_too(self):
        html = (UI / "phone.html").read_text(encoding="utf-8")
        self.assertIn('"Pulse"', html)
        self.assertIn('"Signal"', html)
        self.assertIn("change-kind", html)

    def test_the_previews_show_an_example(self):
        for name, kinds in (("mock.js", ('kind: "pulse"', 'kind: "signal"')), ("phone-mock.js", ('kind: "pulse"', 'kind: "signal"'))):
            src = (UI / name).read_text(encoding="utf-8")
            for kind in kinds:
                self.assertIn(kind, src, name)
        self.assertIn("kind", (UI / "phone-mock.js").read_text(encoding="utf-8").split("/api/changes")[1][:200])


if __name__ == "__main__":
    unittest.main()
