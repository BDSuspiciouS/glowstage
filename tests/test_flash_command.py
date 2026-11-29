"""Your lights as a notification: --flash on the command line and /do/flash links (attention.notify).
Nothing here touches real lights or opens a real port: the lights' workers are recorders."""

import time
import unittest
from unittest import mock

from glowstage import commandline
from glowstage.attention import MAX_ROUNDS, duration
from glowstage.commandline import Command, parse
from glowstage.remote import Remote
from glowstage.state import LightState
from tests.test_attention import Setup


class Notify(Setup):
    def setUp(self):
        super().setUp()
        self.settings(attention=False)             # (a notification doesn't need the switch for programs)
        self.att._ensure_thread = lambda: None     # (the test ticks by hand)

    def run_for(self, seconds, start=100.0, step=0.05):
        t = start
        while t <= start + seconds + 0.2:
            self.att.tick(t)
            t += step

    def test_a_pulse_in_your_color_and_back(self):
        self.assertEqual(self.att.notify("#00E05A", now=100.0), 3)
        self.assertEqual(self.att.painted, {"a", "b", "c"})
        self.run_for(duration())
        for name in "abc":
            sent = self.rec[name].sent
            self.assertEqual({st.color for st, _ in sent[:-1]}, {"#00e05a"})
            self.assertIs(sent[-1][0], self.m.states[name])
        self.assertFalse(self.att.active())

    def test_more_times_last_longer_and_swell_more_often(self):
        self.att.notify("#ff1a1a", rounds=3, now=100.0)
        self.run_for(duration() * 2.5 - 0.2)
        self.assertTrue(self.att.active())
        self.run_for(duration() * 3, start=100.0 + duration() * 2.5)
        levels = [st.brightness for st, _ in self.rec["a"].sent[:-1]]
        peaks = sum(1 for a, b, c in zip(levels, levels[1:], levels[2:]) if b > a and b >= c and b > 50)
        self.assertEqual(peaks, 6)
        self.assertFalse(self.att.active())

    def test_the_number_of_times_is_held_in(self):
        self.att.notify("#ff1a1a", rounds=99, now=100.0)
        self.assertEqual(self.att._pulses["a"].rounds, MAX_ROUNDS)
        self.att.release()
        self.att.notify("#ff1a1a", rounds=0, now=100.0)
        self.assertEqual(self.att._pulses["a"].rounds, 1)

    def test_only_the_lights_asked_for(self):
        self.assertEqual(self.att.notify("#00e05a", ["b"], now=100.0), 1)
        self.assertEqual(self.att.painted, {"b"})
        self.assertEqual(self.rec["a"].sent, [])

    def test_off_and_locked_lights_are_passed_by(self):
        self.m.states["a"] = LightState.from_dict({"on": False})
        self.m.set_locked("b", True)
        self.assertEqual(self.att.notify("#00e05a", now=100.0), 1)
        self.assertEqual(self.att.painted, {"c"})

    def test_no_light_that_can_show_it(self):
        for name in "abc":
            self.m.states[name] = LightState.from_dict({"on": False})
        with self.assertRaises(ValueError):
            self.att.notify("#00e05a", now=100.0)

    def test_not_over_the_light_show(self):
        with mock.patch.object(self.m, "show_running", return_value=True):
            with self.assertRaises(ValueError):
                self.att.notify("#00e05a", now=100.0)
        self.assertFalse(self.att.active())

    def test_a_bad_color(self):
        for bad in ("", "green", "#12345"):
            with self.assertRaises(ValueError):
                self.att.notify(bad, now=100.0)

    def test_it_goes_first_over_a_programs_pulse(self):
        self.settings(attention=True)
        self.assertTrue(self.flash(101, 100.0))       # (Discord, on all three)
        self.att.tick(100.2)
        self.att.notify("#ff1a1a", ["a"], now=100.3)
        self.assertEqual(self.att.painted, {"a"})
        self.assertIs(self.rec["b"].sent[-1][0], self.m.states["b"])     # (given back at once)
        self.att.tick(100.4)
        self.assertEqual(self.rec["a"].sent[-1][0].color, "#ff1a1a")

    def test_with_the_switch_off_it_still_runs_to_its_end(self):
        self.att.notify("#00e05a", now=100.0)
        self.att.tick(100.5)
        self.assertTrue(self.att.active())
        self.assertEqual(self.rec["a"].sent[-1][0].color, "#00e05a")

    def test_turning_the_switch_off_doesnt_end_it_but_programs_pulses_do_end(self):
        self.settings(attention=True)
        self.flash(101, 100.0)
        self.settings(attention=False)
        self.att.tick(100.2)
        self.assertFalse(self.att.active())          # (a program's pulse stops with the switch)


class TheThread(Setup):
    def test_it_starts_for_a_notification_and_ends_by_itself(self):
        self.settings(attention=False)
        self.att.notify("#00e05a")
        self.assertIsNotNone(self.att._thread)
        deadline = time.monotonic() + duration() + 3
        while (self.att.active() or self.att._thread is not None) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.att.active())
        self.assertIsNone(self.att._thread)
        for name in "abc":
            self.assertIs(self.rec[name].sent[-1][0], self.m.states[name])


class TheCommandLine(unittest.TestCase):
    def test_parsing(self):
        p = parse(["--flash", "#0f0", "--times", "3"])
        self.assertEqual(p.command, Command(flash="#00ff00", times=3))
        self.assertTrue(p.asked)
        self.assertEqual(parse(["--flash", "00e05a"]).command.flash, "#00e05a")

    def test_bad_values_are_named(self):
        self.assertIn("--flash 'red' isn't a valid value: ignored", parse(["--flash", "red"]).problems)
        self.assertIsNone(parse(["--flash", "#00ff00", "--times", "9"]).command.times)
        p = parse(["--times", "2"])
        self.assertTrue(p.command.is_empty())
        self.assertIn("--times goes with --flash: ignored", p.problems)

    def test_from_a_file_it_is_checked_again(self):
        c = Command.from_dict({"flash": "#00E05A", "times": 3})
        self.assertEqual((c.flash, c.times), ("#00e05a", 3))
        c = Command.from_dict({"flash": "nope", "times": "x"})
        self.assertEqual((c.flash, c.times), (None, None))
        self.assertEqual(Command.from_dict(Command(flash="#00e05a", times=2).to_dict()), Command(flash="#00e05a", times=2))

    def test_setup_lists_it(self):
        self.assertTrue(any(r["args"].startswith("--flash") for r in commandline.help_for_window()["rows"]))


class Running(Setup):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.att.notify = lambda color, ids=None, rounds=1, now=None: self.calls.append((color, ids, rounds)) or 3

    def test_a_flash_on_every_light(self):
        self.assertFalse(commandline.run(self.m, Command(flash="#00e05a")))     # (it changes nothing)
        self.assertEqual(self.calls, [("#00e05a", None, 1)])

    def test_times_and_a_group(self):
        self.m.devices["b"].group = self.m.devices["c"].group = "room"
        commandline.run(self.m, Command(flash="#ff1a1a", times=3, group="pc"))
        self.assertEqual(self.calls, [("#ff1a1a", ["a"], 3)])

    def test_after_the_other_changes(self):
        order = []
        real = self.m.update
        self.m.update = lambda *a, **k: (order.append("update"), real(*a, **k))[1]
        self.att.notify = lambda *a, **k: order.append("flash") or 3
        commandline.run(self.m, Command(color="#0000ff", flash="#00e05a"))
        self.assertEqual(order, ["update", "flash"])

    def test_a_flash_that_cant_be_shown_is_only_logged(self):
        def refuse(*a, **k):
            raise ValueError("No light can show it now")
        self.att.notify = refuse
        with self.assertLogs("glowstage.commandline", "WARNING"):
            self.assertFalse(commandline.run(self.m, Command(flash="#00e05a")))


class TheLink(Setup):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.answer = 3
        def notify(color, ids=None, rounds=1, now=None):
            if isinstance(self.answer, Exception):
                raise self.answer
            self.calls.append((color, ids, rounds))
            return self.answer
        self.att.notify = notify
        self.r = Remote(self.m, self.m.config, host="127.0.0.1")

    def test_a_color(self):
        self.assertEqual(self.r.link(["flash", "00E05A"]), (200, {"ok": True, "action": "flash/00E05A", "lights": 3}))
        self.assertEqual(self.calls, [("#00e05a", None, 1)])

    def test_a_number_of_times(self):
        code, _ = self.r.link(["flash", "ff1a1a", "3"])
        self.assertEqual(code, 200)
        self.assertEqual(self.calls, [("#ff1a1a", None, 3)])

    def test_bad_links(self):
        self.assertEqual(self.r.link(["flash", "green"])[0], 400)
        self.assertEqual(self.r.link(["flash", "ff1a1a", "9"])[0], 400)
        self.assertEqual(self.r.link(["flash", "ff1a1a", "x"])[0], 400)
        self.assertEqual(self.r.link(["flash"])[0], 404)
        self.assertEqual(self.calls, [])

    def test_nothing_to_flash(self):
        self.answer = ValueError("The light show has the lights now")
        self.assertEqual(self.r.link(["flash", "00e05a"]), (409, {"ok": False, "error": "The light show has the lights now"}))

    def test_it_is_no_undo_step(self):
        before = len(getattr(self.m, "_undo", []) or [])
        self.r.link(["flash", "00e05a"])
        self.assertEqual(len(getattr(self.m, "_undo", []) or []), before)


if __name__ == "__main__":
    unittest.main()
