"""Pulse with the music: the saved option, the brightness factor it gives (pulse.py) and the engine
frames that carry it, with a fake sound (no audio device is ever opened)."""

import tempfile
import unittest
from pathlib import Path

from glowstage import pulse
from glowstage.audio import quiet
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.effects import EFFECTS, HEARING_EFFECTS
from glowstage.manager import DeviceManager, solid
from glowstage.state import LightState

BASE = (200, 100, 50)


def heard(since=99.0, bass=0.0, silent=False):
    snap = quiet()
    snap.update(silent=silent, since_beat=since, bass=bass, level=0.5)
    return snap


def run(audio_at, seconds=2.0, strength=40, soft=False, slow=False, fps=30):
    """The factor over a stretch of time; audio_at(t) is the sound at second t."""
    mem, out = {}, []
    for k in range(int(seconds * fps) + 1):
        t = k / fps
        out.append(pulse.level(mem, 100.0 + t, audio_at(t), strength, soft, slow))
    return out


def beats_every(period, bass=0.0):
    return lambda t: heard(since=t % period, bass=bass)


class TheSavedOption(unittest.TestCase):
    def test_old_states_load_as_off(self):
        old = {"on": True, "brightness": 80, "mode": "color", "color": "#ff8800"}
        self.assertEqual(LightState.from_dict(old).pulse, 0)
        self.assertEqual(LightState.from_dict(None).pulse, 0)

    def test_it_round_trips(self):
        st = LightState.from_dict({"pulse": 40})
        self.assertEqual(LightState.from_dict(st.to_dict()).pulse, 40)
        self.assertEqual(st.patched({"pulse": 0}).pulse, 0)

    def test_it_is_kept_to_zero_to_a_hundred(self):
        self.assertEqual(LightState.from_dict({"pulse": 500}).pulse, 100)
        self.assertEqual(LightState.from_dict({"pulse": -3}).pulse, 0)
        self.assertEqual(LightState.from_dict({"pulse": "junk"}).pulse, 0)
        self.assertEqual(LightState.from_dict({"pulse": None}).pulse, 0)

    def test_only_a_plain_color_that_is_on_pulses_as_one(self):
        self.assertTrue(LightState(pulse=40).pulses_plain)
        self.assertFalse(LightState(pulse=0).pulses_plain)
        self.assertFalse(LightState(pulse=40, mode="effect").pulses_plain)
        self.assertFalse(LightState(pulse=40, on=False).pulses_plain)

    def test_a_pulsing_color_is_not_a_solid_one(self):
        self.assertIsNone(solid(LightState(pulse=40)))
        self.assertIsNotNone(solid(LightState(pulse=0)))


class TheModulation(unittest.TestCase):
    def test_between_beats_it_dips_to_about_two_thirds(self):
        goal = pulse.target(heard(since=0.9), 40)
        self.assertTrue(0.6 <= goal <= 0.7, goal)

    def test_on_the_beat_it_is_full(self):
        self.assertEqual(pulse.target(heard(since=0.0), 40), 1.0)

    def test_the_bass_adds_a_little(self):
        quiet_bass = pulse.target(heard(since=0.9, bass=0.0), 40)
        loud_bass = pulse.target(heard(since=0.9, bass=1.0), 40)
        self.assertGreater(loud_bass, quiet_bass)
        self.assertLess(loud_bass - quiet_bass, 0.1)

    def test_it_never_goes_dark(self):
        for strength in (1, 40, 80, 100):
            for since in (0.0, 0.3, 1.0, 5.0):
                goal = pulse.target(heard(since=since), strength)
                self.assertGreaterEqual(goal, pulse.FLOOR)
                self.assertLessEqual(goal, 1.0)
        self.assertGreaterEqual(min(run(beats_every(0.5), strength=100)), pulse.FLOOR)

    def test_a_stronger_setting_dips_deeper(self):
        levels = [pulse.target(heard(since=0.9), s) for s in (10, 40, 70, 100)]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertLess(len(set(levels)), 5)

    def test_silence_is_the_normal_brightness(self):
        self.assertEqual(pulse.target(heard(silent=True), 100), 1.0)
        levels = run(lambda t: heard(since=99.0, silent=True), seconds=20.0)
        self.assertTrue(all(v == 1.0 for v in levels))     # (no slow drift to dim)

    def test_the_beat_comes_back_in_about_a_tenth_of_a_second(self):
        mem = {}
        for k in range(60):                                # long between beats: it sits low
            pulse.level(mem, 100.0 + k / 30, heard(since=1.0), 40)
        low = mem["level"]
        self.assertLess(low, 0.72)
        at = 102.0
        first = pulse.level(mem, at, heard(since=0.0), 40)
        self.assertLess(first, 1.0)                        # not instant
        self.assertGreater(first, low)
        later = pulse.level(mem, at + 0.12, heard(since=0.12), 40)
        self.assertGreater(later, 0.95)                    # nearly full within ~120 ms

    def test_it_falls_slower_than_it_rises(self):
        def time_to(goal_audio, start, reached):
            mem = {"at": 100.0, "level": start}
            t = 100.0
            for _ in range(300):
                t += 0.01
                v = pulse.level(mem, t, goal_audio, 40)
                if reached(v):
                    return t - 100.0
            return 99.0
        rise = time_to(heard(since=0.0), 0.65, lambda v: v >= 0.65 + 0.9 * 0.35)
        # (the same sound decays by itself; hold the beat's swell at zero to time the glide alone)
        fall = time_to(heard(since=50.0), 1.0, lambda v: v <= 1 - 0.9 * 0.35)
        self.assertLess(rise, 0.13)
        self.assertGreater(fall, rise * 1.5)

    def test_a_pulse_sequence_is_never_a_flash(self):
        levels = run(beats_every(0.5, bass=0.6), seconds=6.0, strength=100)
        step = max(abs(b - a) for a, b in zip(levels, levels[1:]))
        self.assertLess(step, 0.35)                        # from one frame to the next, at 30 fps

    def test_the_swell_follows_the_beat_period(self):
        levels = run(beats_every(0.8), seconds=6.0)       # (75 beats a minute)
        late = levels[60:]
        self.assertGreater(max(late), 0.95)
        self.assertLess(min(late), 0.75)

    def test_music_without_a_clear_beat_sits_halfway(self):
        goal = pulse.target(heard(since=20.0), 40)
        self.assertAlmostEqual(goal, 1 - pulse.depth(40) * (1 - pulse.NO_BEAT_HOLD), places=3)

    def test_soften_flashes_is_gentler_but_still_a_pulse(self):
        normal = run(beats_every(0.5), seconds=4.0)[60:]
        soft = run(beats_every(0.5), seconds=4.0, soft=True)[60:]
        self.assertGreater(min(soft), min(normal))
        self.assertLess(min(soft), 0.9)                    # still visible
        self.assertGreater(max(soft) - min(soft), 0.08)

    def test_slow_lights_get_a_shallower_swell(self):
        normal = run(beats_every(0.5), seconds=4.0)[60:]
        slow = run(beats_every(0.5), seconds=4.0, slow=True)[60:]
        self.assertGreater(min(slow), min(normal))
        self.assertGreater(min(slow), 0.8)

    def test_a_light_that_was_not_drawn_for_a_while_starts_from_full(self):
        mem = {}
        pulse.level(mem, 100.0, heard(since=0.9), 40)
        self.assertEqual(pulse.level(mem, 110.0, heard(since=0.9), 40), 1.0)


class FakeStrip(Device):
    def __init__(self, dev_id, fps=30):
        super().__init__(dev_id, dev_id)
        self.online, self.streaming, self.pixel_count = True, True, 4
        self.max_fps = fps
        self.frames = []

    def apply(self, state):
        pass

    def send_frame(self, colors):
        self.frames.append(colors)


class FakeAudio:
    """Stands in for the analyzer: counts how often it is asked, and answers what the test says."""
    def __init__(self):
        self.asked = 0
        self.source, self.device, self.device_kind = "", "", "local"
        self.sound = heard(silent=True)

    def request(self, pc_sound=False):
        self.asked += 1
        return self.sound


class InTheEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.d = FakeStrip("a")
        self.m._register(self.d)
        self.e = self.m.engine
        self.e.audio = FakeAudio()
        self.e.show.update = lambda heard, now, intensity, strobe, sync: {}
        self.t = 1000.0

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def frame(self, sound=None, step=1 / 30, dev=None):
        """One engine frame `step` after the last, hearing `sound`; the first LED it sent."""
        dev = dev or self.d
        if sound is not None:
            self.e.audio.sound = sound
        self.t += step
        self.e._last.clear()
        self.e._frame(self.t)
        return dev.frames[-1][0] if dev.frames else None

    def steady_look(self, look):
        """Make a look draw one color, so that only the pulse changes what the light shows."""
        real = EFFECTS[look].render
        EFFECTS[look].render = lambda *a: [BASE] * 4
        self.addCleanup(setattr, EFFECTS[look], "render", real)

    def settle(self, sound, frames=20, **kw):
        out = None
        for _ in range(frames):
            out = self.frame(sound, **kw)
        return out

    def test_a_look_pulses_with_the_beat(self):
        self.steady_look("rainbow")
        self.m.update(None, {"on": True, "mode": "effect", "effect": "rainbow", "pulse": 40})
        between = self.settle(heard(since=1.0))
        on_beat = self.settle(heard(since=0.0), frames=8)
        self.assertLess(between[0], BASE[0] * 0.75)
        self.assertGreater(between[0], BASE[0] * 0.55)
        self.assertGreaterEqual(on_beat[0], BASE[0] * 0.97)
        self.assertAlmostEqual(between[1] / BASE[1], between[0] / BASE[0], delta=0.03)   # (the hue stays)

    def test_a_real_rainbow_is_dimmed_never_brightened(self):
        self.m.update(None, {"on": True, "mode": "effect", "effect": "rainbow", "pulse": 40})
        pulsing = self.settle(heard(since=1.0), frames=20)
        self.m.update(None, {"pulse": 0})
        plain = self.frame(heard(since=1.0), step=0)       # the same moment, without the option
        self.assertTrue(all(p <= q for p, q in zip(pulsing, plain)))
        self.assertLess(sum(pulsing), sum(plain) * 0.8)

    def test_without_the_option_nothing_changes_and_no_sound_is_asked_for(self):
        self.steady_look("rainbow")
        self.m.update(None, {"on": True, "mode": "effect", "effect": "rainbow", "pulse": 0})
        self.assertEqual(self.settle(heard(since=1.0)), BASE)
        self.assertEqual(self.e.audio.asked, 0)

    def test_a_plain_color_pulses_too(self):
        self.m.update(None, {"on": True, "mode": "color", "color": "#c86432", "pulse": 40})
        between = self.settle(heard(since=1.0))
        on_beat = self.settle(heard(since=0.0), frames=8)
        self.assertLess(between[0], BASE[0] * 0.75)
        self.assertGreaterEqual(on_beat[0], BASE[0] * 0.97)
        self.assertAlmostEqual(between[1] / between[0], BASE[1] / BASE[0], delta=0.03)

    def test_a_plain_color_without_the_option_is_not_streamed(self):
        self.m.update(None, {"on": True, "mode": "color", "color": "#c86432", "pulse": 0})
        self.assertEqual(self.m.stream_targets(), [])
        self.m.update(None, {"pulse": 40})
        self.assertEqual(len(self.m.stream_targets()), 1)

    def test_a_pulsing_color_whose_old_look_was_the_show_does_not_start_the_show(self):
        self.m.update(None, {"on": True, "mode": "color", "effect": "music_show", "pulse": 40})
        self.settle(heard(since=1.0), frames=3)
        self.assertFalse(self.e.show_active)

    def test_silence_shows_the_normal_brightness(self):
        self.m.update(None, {"on": True, "mode": "color", "color": "#c86432", "pulse": 100})
        self.assertEqual(self.settle(heard(silent=True), frames=90), BASE)

    def test_the_sound_is_only_asked_for_while_a_light_wants_it(self):
        self.m.update(None, {"on": True, "mode": "effect", "effect": "rainbow", "pulse": 0})
        self.settle(heard(since=1.0), frames=5)
        self.assertEqual(self.e.audio.asked, 0)
        self.m.update(None, {"pulse": 40})
        self.settle(heard(since=1.0), frames=5)
        self.assertEqual(self.e.audio.asked, 5)
        self.m.update(None, {"pulse": 0})
        self.settle(heard(since=1.0), frames=5)
        self.assertEqual(self.e.audio.asked, 5)

    def test_the_music_looks_ignore_it(self):
        for look in sorted(HEARING_EFFECTS):
            self.assertNotIn(look, ("", None))
        self.steady_look("music_pulse")
        self.m.update(None, {"on": True, "mode": "effect", "effect": "music_pulse", "pulse": 100})
        self.assertEqual(self.settle(heard(since=1.0)), BASE)

    def test_the_light_show_ignores_it(self):
        self.steady_look("music_show")
        self.m.update(None, {"on": True, "mode": "effect", "effect": "music_show", "pulse": 100})
        self.assertEqual(self.settle(heard(since=1.0)), BASE)

    def test_a_slow_light_gets_the_gentle_version(self):
        slow = FakeStrip("b", fps=10)
        self.m._register(slow)
        self.steady_look("rainbow")
        self.m.update(None, {"on": True, "mode": "effect", "effect": "rainbow", "pulse": 40})
        for _ in range(30):
            self.frame(heard(since=1.0))
        fast_low, slow_low = self.d.frames[-1][0][0], slow.frames[-1][0][0]
        self.assertGreater(slow_low, fast_low)
        self.assertGreater(slow_low, BASE[0] * 0.8)

    def test_the_night_limit_and_balance_still_apply(self):
        self.d.cap = 50
        self.d.set_balance(0, 50)
        self.m.update(None, {"on": True, "mode": "color", "color": "#c86432", "pulse": 40})
        shown = self.settle(heard(since=0.0), frames=8)
        self.assertLess(shown[0], BASE[0] * 0.5)           # half the brightness (the limit), then halved again by the balance

    def test_soften_flashes_still_shows_a_pulse(self):
        self.m.config["settings"]["soft_flashes"] = True
        self.m.update(None, {"on": True, "mode": "color", "color": "#c86432", "pulse": 40})
        seen = []
        for k in range(150):                               # a beat every half second, for 5 s
            seen.append(self.frame(heard(since=(k / 30) % 0.5))[0])
        late = seen[60:]
        self.assertGreater(max(late), BASE[0] * 0.95)
        self.assertLess(min(late), BASE[0] * 0.85)

    def test_the_sync_delay_is_respected(self):
        self.m.update(None, {"on": True, "mode": "color", "color": "#c86432", "pulse": 40})
        self.m.show_sync = lambda: {"ms": 300}
        self.settle(heard(since=1.0), frames=30)
        on_beat = self.frame(heard(since=0.0))             # the beat is only heard 300 ms later
        self.assertLess(on_beat[0], BASE[0] * 0.8)


class TheDevice(unittest.TestCase):
    def test_a_pulsing_color_starts_the_stream(self):
        class Probe(FakeStrip):
            apply = Device.apply
            def begin_stream(self, state): self.began = True
            def show_color(self, rgb, state): self.shown = rgb
            def power_off(self): pass
        d = Probe("p")
        d.streaming = False
        d.apply(LightState(pulse=40, color="#ff0000"))
        self.assertTrue(d.streaming)
        self.assertTrue(d.began)
        d.apply(LightState(pulse=0, color="#ff0000"))
        self.assertFalse(d.streaming)
        self.assertEqual(d.shown, (255, 0, 0))


if __name__ == "__main__":
    unittest.main()
