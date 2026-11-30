"""Places that only send a light its own state again (the end of Find me and of the Balance test, unlocking,
a shutdown called off, a changed balance, a resized zone) keep the red of the muted microphone and the glow
for a program, like the overlays do. Same fakes as test_pulse_survives: no Windows, no real lights."""

import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from tests.test_pulse_survives import GLOW, SLACK, Pulses


class Cases:
    """The tests; the two classes below paint the keyboard first, red for the mute or the glow."""

    paint = ""

    def last(self):
        self.assertTrue(self.sent)
        return self.sent[-1][0]

    def check(self):
        self.last()
        self.assertEqual([st.color for st, _ in self.sent], [self.paint] * len(self.sent))   # (not once its own look in between)

    def test_the_end_of_find_me(self):
        self.sent.clear()
        self.m._flash(self.kb.id, 0.0)
        self.check()

    def test_the_end_of_the_balance_test(self):
        self.m._tests[self.kb.id] = threading.Event()
        self.sent.clear()
        self.m._stop_color_test(self.kb.id, restore=True)
        self.check()

    def test_the_white_of_the_balance_window_goes_off(self):
        self.m.show_white(self.kb.id, True)
        self.sent.clear()
        self.m.show_white(self.kb.id, False)
        self.check()

    def test_a_changed_balance(self):
        self.sent.clear()
        self.m.set_balance(self.kb.id, 10, 90)
        self.check()

    def test_leaving_a_light_alone_and_letting_go_again(self):
        self.sent.clear()
        self.m.set_locked(self.kb.id, True)
        self.check()
        self.sent.clear()
        self.m.set_locked(self.kb.id, False)
        self.check()

    def test_a_shutdown_called_off(self):
        self.sent.clear()
        with mock.patch.object(self.m.engine, "restart"):
            self.m.resume_after_shutdown_called_off()
        self.check()

    def test_a_resized_zone(self):
        self.m.openrgb = SimpleNamespace(save_zone_size=lambda *a: None)
        self.sent.clear()
        self.m.resize_zone(self.kb.id, 0, 4)
        self.check()


class MuteRed(Cases, Pulses):
    paint = "#ff0000"

    def setUp(self):
        super().setUp()
        self.mute()


class GlowOn(Cases, Pulses):
    paint = SLACK

    def setUp(self):
        super().setUp()
        self.pulse_then_glow()
        self.assertEqual(self.sent[-1][0].brightness, GLOW)


class TheBalanceWindowWins(Pulses):
    """While a light's Balance window shows its white, that white is what you look at: no red over it."""

    def test_an_overlay_resend_keeps_the_white(self):
        self.mute()
        self.m.show_white(self.kb.id, True)
        for part in self.overlays():
            self.sent.clear()
            part.reapply()
            if self.sent:
                self.assertEqual(self.sent[-1][0].color, "#ffffff", type(part).__name__)

    def test_a_mute_while_it_is_open_waits_until_it_closes(self):
        self.settings(mic_mute_light=self.kb.id)
        self.m.show_white(self.kb.id, True)
        self.m.micmute.mic = type("Mic", (), {"muted": staticmethod(lambda: True)})()
        self.sent.clear()
        self.m.micmute._show(True)
        self.assertNotIn("#ff0000", [st.color for st, _ in self.sent])
        self.m.show_white(self.kb.id, False)
        self.assertEqual(self.sent[-1][0].color, "#ff0000")     # (closed: the mute shows)


class NothingPainted(Pulses):
    def test_without_either_the_light_gets_its_own_look(self):
        self.m._flash(self.kb.id, 0.0)
        self.assertEqual(self.sent[-1][0].color, "#00ff00")


if __name__ == "__main__":
    unittest.main()
