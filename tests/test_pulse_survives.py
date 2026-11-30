"""The program pulse and its soft glow (attention.py) next to the parts that send a light "its own state
again": the key overlays, a light that comes back, the night limit, and the red of the muted microphone.
Same fakes as test_overlays_together: no Windows, workers that record what they are handed."""

import datetime
import unittest
from types import SimpleNamespace
from unittest import mock

from glowstage import night as night_module
from glowstage.attention import duration, glow_level
from glowstage.state import LightState
from tests.test_overlays_together import Together

SLACK = "#e01e5a"
GLOW = glow_level(100)


class Pulses(Together):
    """The keyboard is the light that pulses, and the one that glows."""

    def setUp(self):
        super().setUp()
        self.kb.fades = True
        self.settings(attention=True, attention_glow=True, attention_glow_light=self.kb.id,
                      attention_lights="light:" + self.kb.id, attention_full_screen=False)
        self.att = self.m.attention
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 100})

    def tearDown(self):
        self.att.stop()
        super().tearDown()

    def overlays(self):
        return (self.m.locks, self.m.volume, self.m.timerkeys, self.m.gamekeys, self.m.hotkeyglow, self.m.micmute)

    def run_ticks(self, start, end, step=0.05):
        t = start
        while t < end:
            self.att.tick(t)
            t += step
        return t

    def pulse_then_glow(self):
        """A program flashes; the pulse runs out; the glow is on the keyboard."""
        self.assertTrue(self.att.flashed("slack.exe", 0, 5, 100.0))
        t = self.run_ticks(100.0, 100.0 + duration() + 0.3)
        self.assertEqual(self.att.painted, {self.kb.id})
        self.assertEqual(self.sent[-1][0].color, SLACK)
        self.assertEqual(self.sent[-1][0].brightness, GLOW)
        return t

    def own(self):
        return self.m.states[self.kb.id]

    def mute(self):
        self.settings(mic_mute_light=self.kb.id)
        self.m.micmute.mic = type("Mic", (), {"muted": staticmethod(lambda: True)})()
        self.m.micmute._show(True)
        self.assertEqual(self.m.micmute.painted, self.kb.id)


class OverlaysResend(Pulses):
    def test_the_glow_stays_when_an_overlay_sends_the_light_its_state(self):
        t = self.pulse_then_glow()
        self.att.tick(t)
        for part in self.overlays():
            self.sent.clear()
            part.reapply()
            self.assertEqual([(st.color, st.brightness) for st, _ in self.sent], [(SLACK, GLOW)], type(part).__name__)

    def test_the_pulse_keeps_its_color_when_an_overlay_sends_the_light_its_state(self):
        self.att.flashed("slack.exe", 0, 5, 100.0)
        self.att.tick(100.0)
        self.att.tick(100.2)
        shown = self.sent[-1][0]
        self.assertEqual(shown.color, SLACK)
        self.sent.clear()
        self.m.locks.reapply()
        self.assertEqual([st.color for st, _ in self.sent], [SLACK])
        self.assertEqual(self.sent[-1][0].brightness, shown.brightness)

    def test_when_the_glow_is_over_an_overlay_sends_its_own_look(self):
        self.pulse_then_glow()
        self.att.fronted("slack.exe", 5)           # (you looked)
        self.sent.clear()
        self.m.locks.reapply()
        self.assertEqual([st.color for st, _ in self.sent], ["#00ff00"])

    def test_a_change_of_yours_is_not_painted_over_by_the_glow(self):
        self.pulse_then_glow()
        self.m.update([self.kb.id], {"color": "#0000ff"})
        self.sent.clear()
        self.m.locks.reapply()                      # (before the pulse thread has noticed the change)
        self.assertEqual([st.color for st, _ in self.sent], ["#0000ff"])

    def test_the_night_limit_does_not_wipe_the_glow(self):
        self.pulse_then_glow()
        self.sent.clear()
        noon = datetime.datetime(2026, 1, 5, 12, 0).timestamp()
        with mock.patch.object(night_module, "time", SimpleNamespace(time=lambda: noon)):     # (configure looks at the clock: noon, not the real night)
            self.m.night.configure(True, "23:00", "07:00", 30)
        self.assertTrue(self.m.night.tick(datetime.datetime(2026, 1, 5, 23, 30).timestamp()))
        self.assertEqual({(st.color, st.brightness) for st, _ in self.sent}, {(SLACK, GLOW)})


class LightComesBack(Pulses):
    def test_the_glow_is_back_when_the_light_comes_back(self):
        t = self.pulse_then_glow()
        self.kb.online = False
        self.att.tick(t + 1)
        self.assertEqual(self.att.painted, {self.kb.id})          # (it waits for the light: you haven't looked)
        self.kb.online = True
        self.sent.clear()
        self.m._came_online(self.kb)
        self.assertEqual([(st.color, st.brightness) for st, _ in self.sent][-1], (SLACK, GLOW))
        self.assertIs(self.sent[0][0], self.own())                 # (it got its own state first, then the glow)

    def test_a_pulse_that_met_an_offline_light_ends_and_gives_the_look_back(self):
        self.att.flashed("slack.exe", 0, 5, 100.0)
        self.att.tick(100.0)
        self.kb.online = False
        self.att.tick(100.3)
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.sent[-1][0], self.own())
        self.kb.online = True
        self.m._came_online(self.kb)
        self.assertIs(self.sent[-1][0], self.own())                # (no color left over from the pulse)


class MuteOnTheSameLight(Pulses):
    def test_the_mute_that_starts_during_the_glow_keeps_its_red_when_you_look(self):
        t = self.pulse_then_glow()
        self.mute()
        self.att.tick(t + 0.1)
        self.assertEqual(self.att.painted, frozenset())            # (the mute outranks the glow)
        self.sent.clear()
        self.att.fronted("slack.exe", 5)
        self.att.tick(t + 0.2)
        self.assertTrue(all(st.color == "#ff0000" for st, _ in self.sent))

    def test_the_mute_that_starts_during_a_pulse_is_not_painted_over(self):
        self.att.flashed("slack.exe", 0, 5, 100.0)
        self.att.tick(100.0)
        self.att.tick(100.2)
        self.mute()
        self.sent.clear()
        self.run_ticks(100.3, 100.0 + duration() + 0.3)
        self.assertEqual({st.color for st, _ in self.sent}, {"#ff0000"})       # (nothing but the red, at the end too)
        self.assertEqual(self.att.painted, frozenset())

    def test_the_light_that_comes_back_shows_the_mute_not_the_glow(self):
        t = self.pulse_then_glow()
        self.mute()
        self.att.tick(t + 0.1)
        self.sent.clear()
        self.m._came_online(self.kb)
        self.assertEqual(self.sent[-1][0].color, "#ff0000")


class OtherChanges(Pulses):
    """Presets, schedules, Undo and the phone all change the state (manager._apply); the light show and an
    automatic look do the same. The pulse lets go of a light whose state changed and never paints it back."""

    def test_a_change_is_not_painted_over_by_the_pulse(self):
        self.att.flashed("slack.exe", 0, 5, 100.0)
        self.att.tick(100.0)
        self.m.update([self.kb.id], {"color": "#0000ff"})
        self.sent.clear()
        self.run_ticks(100.1, 100.0 + duration() + 0.5)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.att.painted, frozenset())

    def test_a_change_is_not_painted_over_by_the_glow(self):
        t = self.pulse_then_glow()
        self.m.update([self.kb.id], {"color": "#0000ff"})
        self.sent.clear()
        self.att.tick(t + 0.1)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.att.painted, frozenset())

    def test_the_light_show_ends_the_glow_and_gives_the_look_back(self):
        t = self.pulse_then_glow()
        self.m.show_running = lambda: True
        self.sent.clear()
        self.att.tick(t + 0.1)
        self.assertEqual(self.att.painted, frozenset())
        self.assertIs(self.sent[-1][0], self.own())


if __name__ == "__main__":
    unittest.main()
