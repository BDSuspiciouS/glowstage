"""Fixes in the light show's listening and flashing (audio.py, show.py, pulse.py): a failing sound
output, bad samples, never more than three flashes a second, a stream that is reopened, the id of the
loopback, phrase lines and the pulse. Synthetic sound and fake soundcard objects only: no
microphone, speaker or sound is ever opened."""

from __future__ import annotations

import random
import threading
import time
import unittest
from unittest import mock

import numpy as np

from glowstage import audio, pulse, show
from glowstage.audio import BLOCK, BLOCK_RATE, FLASH_GAP, AudioAnalyzer, beat_age, beat_clarity, quiet
from glowstage.show import ShowDirector
from tests.test_mic import FakeDevice, FakeSoundcard, analyzer_for

RNG = np.random.default_rng(3)


def music(rms: float = 0.2, blocks: int = 1) -> np.ndarray:
    return (RNG.standard_normal((BLOCK * blocks, 2)) * rms).astype(np.float32)


class _Genre:
    error = ""
    model_name = ""

    def request(self) -> dict:
        return {"style": "edm", "top": [], "mood": None, "confidence": 0.9}


def director(bpm: float = 128.0) -> ShowDirector:
    d = ShowDirector(_Genre())
    d._rng = random.Random(5)
    d.bpm = bpm
    return d


class ASoundOutputThatFails(unittest.TestCase):
    def test_the_lights_do_not_freeze_and_questions_are_still_answered(self):
        answered = []

        class Broken:
            def default_speaker(self_inner):
                a._jobs.put(job)            # (a question arrives while the output is down)
                raise RuntimeError("no sound output")

        def job(sc):
            answered.append(True)
            a._wanted_until = 0.0           # ... and then nothing needs the sound any more

        a = AudioAnalyzer()
        a._wanted_until = time.monotonic() + 100
        a._snap = dict(quiet(), silent=False, bass=0.9, level=0.8)
        started = time.monotonic()
        a._step(Broken())
        self.assertTrue(answered, "the job was served during the wait")
        self.assertTrue(a._snap["silent"], "the last analysis is not kept")
        self.assertEqual(a._snap["bass"], 0.0)
        self.assertLess(time.monotonic() - started, 1.5, "the wait ends when nothing needs the sound")

    def test_the_wait_ends_when_the_source_changes(self):
        a = AudioAnalyzer()
        a._wanted_until = time.monotonic() + 100
        a._retry = 30.0
        started = time.monotonic()
        a._jobs.put(lambda sc: a.set_source("default", "Microphone"))
        a._wait_for(None, a._source_now(), 30.0)
        self.assertLess(time.monotonic() - started, 1.5)


class BadSamples(unittest.TestCase):
    def test_a_nan_or_infinite_sample_does_not_poison_the_analysis(self):
        a = AudioAnalyzer()
        for _ in range(10):
            a._analyze(music())
        bad = music()
        bad[5, 0], bad[9, 1], bad[20, 0] = np.nan, np.inf, -np.inf
        a._analyze(bad)
        for _ in range(10):
            a._analyze(music())
        for value in (a._band_max, a._bands, a._buf):
            self.assertTrue(np.isfinite(value).all())
        self.assertTrue(np.isfinite(a._level_max))
        snap = a._snap
        self.assertTrue(all(np.isfinite(snap[k]) for k in ("level", "bass", "mid", "treble", "rms", "bass_raw", "high_raw")))
        self.assertGreater(snap["bass"] + snap["mid"] + snap["treble"], 0.0, "the bands still follow the sound")

    def test_ema_ignores_a_non_finite_reading(self):
        self.assertEqual(show._ema(0.5, float("nan"), 0.02, 0.1), 0.5)
        self.assertEqual(show._ema(0.5, float("inf"), 0.02, 0.1), 0.5)
        self.assertEqual(show._ema(float("nan"), 0.25, 0.02, 0.1), 0.25)
        self.assertEqual(show._ema(float("nan"), float("nan"), 0.02, 0.1), 0.0)
        self.assertAlmostEqual(show._ema(0.0, 1.0, 0.1, 0.1), 1 - np.exp(-1))

    def test_the_show_recovers_after_a_nan_bass(self):
        d = director()
        t = 0.0
        for k in range(200):
            a = dict(quiet(), silent=False, bass=float("nan") if k == 50 else 0.7, mid=0.4, rms=0.3,
                     level=0.6, bpm=128.0, bpm_conf=0.9)
            f = d.update(a, t, 0.7, True)
            t += 0.02
        self.assertTrue(np.isfinite(f.bass) and f.bass > 0.5, f.bass)
        self.assertTrue(np.isfinite(d._bass_env) and np.isfinite(d._level))


class NeverMoreThanThreeFlashesASecond(unittest.TestCase):
    def strobe_starts(self, bpm: float, remaining: float, seconds: float = 12.0) -> list[float]:
        """When the build-up strobe starts a flash, with the drop always `remaining` beats away."""
        d = director(bpm)
        d.section = "build"
        d.frame.hard = 0.8
        lead = d._lead * bpm / 60
        starts, was, t = [], False, 0.0
        while t < seconds:
            d._beat = t * bpm / 60
            d._drop_at = d._beat + lead + remaining
            d._countdown(d.frame, t, lead, True)
            if d.frame.strobe and not was:
                starts.append(t)
            was = d.frame.strobe
            t += 0.01
        return starts

    def test_the_strobe_stays_on_the_beat_and_under_three_a_second(self):
        for bpm in (70, 100, 128, 150, 176, 190):
            for remaining in (20, 6, 2):         # 1, 2 and 4 flashes per beat as the drop gets close
                starts = self.strobe_starts(bpm, remaining)
                self.assertGreater(len(starts), 3, (bpm, remaining))
                gaps = np.diff(starts)
                self.assertGreaterEqual(gaps.min(), FLASH_GAP - 1e-9, (bpm, remaining, gaps.min()))
                self.assertLessEqual(len(starts) / 12.0, 3.0, (bpm, remaining))

    def test_it_still_speeds_up_where_that_is_allowed(self):
        slow = len(self.strobe_starts(70, 20))
        quick = len(self.strobe_starts(70, 2))
        self.assertGreater(quick, slow * 1.5)      # (4 a beat at 70 BPM is 4.7 a second: it takes 2 a beat)
        # ... and the flashes are chosen per beat, not dropped at random: they sit on the beat grid
        starts = self.strobe_starts(128, 20)
        beats = np.array(starts[1:]) * 128 / 60 + show.LEAD * 128 / 60       # (the lights run LEAD ahead of the clock)
        self.assertLess(np.abs(beats - np.round(beats)).max(), 0.05)

    def test_a_clock_that_steps_back_cannot_double_a_flash(self):
        d = director(150)
        d.section = "build"
        d.frame.hard = 0.8
        starts, was = [], False
        for k in range(300):
            t = k * 0.01
            d._beat = (t % 0.2) * 2.5      # (the beat clock keeps jumping back to just before a flash)
            d._drop_at = d._beat + 20
            d._countdown(d.frame, t, 0.0, True)
            if d.frame.strobe and not was:
                starts.append(t)
            was = d.frame.strobe
        self.assertGreater(len(starts), 1)
        self.assertGreaterEqual(np.diff(starts).min(), FLASH_GAP - 1e-9)

    def test_above_the_limit_the_looks_run_at_half_time(self):
        self.assertTrue(director(185)._half_time(show.STYLES["edm"]))
        self.assertTrue(director(190)._half_time(show.STYLES["techno"]))
        self.assertFalse(director(150)._half_time(show.STYLES["edm"]))
        d = director(185)
        f = d.update(dict(quiet(), silent=False, bpm=185.0, bpm_conf=0.9), 1.0)
        self.assertTrue(f.half)
        self.assertLessEqual(f.bpm * 1.0, 95.0)      # (the looks beat at half the tempo: 3 a second at most)

    def test_how_clearly_the_sound_has_a_beat(self):
        """beat_clarity: what the automatic start by music goes by (the tempo and the beats are beat.py's)."""
        n = int(BLOCK_RATE * 8)
        for bpm in (75, 100, 128, 150, 185):
            period = BLOCK_RATE * 60 / bpm
            onsets = np.zeros(n)
            onsets[np.round(np.arange(0, n - 1, period)).astype(int)] = 1.0
            self.assertGreaterEqual(beat_clarity(onsets), 0.7, bpm)
        noise = np.random.default_rng(8).random(n)                # (talk, a game: nothing that repeats)
        self.assertLess(beat_clarity(noise), 0.5)
        self.assertEqual(beat_clarity(np.zeros(n)), 0.0)
        self.assertEqual(beat_clarity(np.ones(n)), 0.0)
        self.assertEqual(beat_clarity(np.ones(int(BLOCK_RATE * 2))), 0.0)     # (too short to say)

    def test_a_kick_within_a_third_of_a_second_is_not_a_new_one(self):
        mem = {}
        times = [10.0, 10.25, 10.5, 10.75, 11.0]       # (beats four a second)
        kept = []
        for now in (10.0, 10.1, 10.26, 10.4, 10.51, 10.76, 11.01):
            ago = [now - t for t in times if t <= now][-6:]
            kept.append(round(beat_age(mem, {"beats_ago": ago, "since_beat": ago[-1]}, now), 2))
        # a beat counts only when it comes 0.34 s after the last one that counted: 10.0, 10.5, 11.0
        self.assertEqual(kept, [0.0, 0.1, 0.26, 0.4, 0.01, 0.26, 0.01])
        self.assertEqual(beat_age({}, {"beats_ago": [], "since_beat": 0.2}, 5.0), 0.2)
        self.assertEqual(beat_age({}, {}, 5.0), 99.0)

    def test_the_kick_pump_ignores_a_fast_second_kick(self):
        d = director(128)
        d.style_id = "hiphop"
        self.assertEqual(show.STYLES["hiphop"].pump, "kick")
        loud = dict(quiet(), silent=False, bpm=128.0, bpm_conf=0.9, level=0.6, rms=0.3)
        f = d.update(dict(loud, beats_ago=[0.0], since_beat=0.0), 5.0, 0.7, True)
        self.assertAlmostEqual(f.kick, 1.0, places=6)
        f = d.update(dict(loud, beats_ago=[0.25, 0.0], since_beat=0.0), 5.25, 0.7, True)     # a kick 0.25 s later
        self.assertAlmostEqual(f.kick, float(np.exp(-0.25 / 0.1)), places=6, msg="no new flash")
        f = d.update(dict(loud, beats_ago=[0.5, 0.25, 0.0], since_beat=0.0), 5.5, 0.7, True)  # 0.5 s after the first
        self.assertAlmostEqual(f.kick, 1.0, places=6)

    def test_a_snare_roll_flashes_the_light_at_most_three_times_a_second(self):
        d = director(128)
        d.section = "build"
        flashes, last = [], d._hit_flash
        t, ago = 10.0, 99.0
        while t < 13.0:
            ago = (t % 0.1) + 0.001        # (a snare every 0.1 s: a full-speed roll)
            d.update(dict(quiet(), silent=False, bpm=128.0, bpm_conf=0.9, level=0.6, rms=0.3, hit_ago=ago), t, 0.7, True)
            if d._hit_flash != last:
                flashes.append(d._hit_flash)
                last = d._hit_flash
            t += 0.02
        self.assertGreater(len(flashes), 3)
        self.assertGreaterEqual(np.diff(flashes).min(), FLASH_GAP - 1e-9)


class AStreamThatIsReopened(unittest.TestCase):
    def test_the_same_stream_is_not_started_over(self):
        a = AudioAnalyzer()
        a._begin(("pc", "spk-1"))
        for _ in range(40):
            a._analyze(music())
        gain, level = a._band_max.copy(), a._level_max
        a._begin(("pc", "spk-1"))                   # (the fallback from one program, every 30 s)
        np.testing.assert_array_equal(a._band_max, gain)
        self.assertEqual(a._level_max, level)
        a._begin(("pc", "spk-2"))                   # (another output)
        self.assertTrue((a._band_max == 1e-3).all())

    def test_the_fallback_to_the_pc_sound_resets_once(self):
        sc = FakeSoundcard([FakeDevice("mic-1", "Microphone")])
        a = analyzer_for(sc)
        resets = []
        real = a._reset
        a._reset = lambda: (resets.append(1), real())
        with mock.patch.object(audio, "output_kind", return_value="local"):
            for _ in range(3):
                a._wanted_until = time.monotonic() + 100
                a._listen_pc(sc, "app:spotify.exe", 30.0)
        self.assertEqual(len(resets), 1)
        a._stream_key = None                        # (stopped and started again)
        with mock.patch.object(audio, "output_kind", return_value="local"):
            a._wanted_until = time.monotonic() + 100
            a._listen_pc(sc, "app:spotify.exe", 30.0)
        self.assertEqual(len(resets), 2)

    def test_a_fresh_start_does_not_burst_to_full_scale(self):
        a = AudioAnalyzer()
        a._begin(("pc", "spk-1"))
        a._analyze(music(0.3))                      # (the first block reads full scale against a gain of nothing)
        self.assertTrue(a._snap["silent"])
        self.assertEqual(a._snap["bass"], 0.0)
        self.assertEqual(max(a._snap["bands"]), 0.0)
        for _ in range(int(0.5 * BLOCK_RATE) + 2):
            a._analyze(music(0.3))
        self.assertFalse(a._snap["silent"])

    def test_the_loopback_is_opened_by_the_id_of_the_speaker(self):
        asked = []

        class Soundcard(FakeSoundcard):
            def get_microphone(self, id, include_loopback=False):
                asked.append(id)
                return super().get_microphone(id, include_loopback)

        sc = Soundcard([FakeDevice("mic-1", "Microphone")])
        sc.speaker = FakeDevice("{0.0.0.00000000}.{abc}", "Speakers (Same Name)")
        a = analyzer_for(sc)
        with mock.patch.object(audio, "output_kind", return_value="local"):
            a._listen_pc(sc)
        self.assertEqual(asked, ["{0.0.0.00000000}.{abc}"])
        asked.clear()
        sc.loopback.blocks = 5
        a._ensure_thread = lambda: threading.Timer(0.05, a._serve_jobs, [sc]).start()   # (stands for the audio thread)
        with mock.patch.object(audio, "output_kind", return_value="local"):
            result = a.probe(timeout=3)            # ("Check my setup" opens it the same way)
        self.assertEqual(asked, ["{0.0.0.00000000}.{abc}"])
        self.assertEqual(result["device"], "Speakers (Same Name)")


class PhraseLines(unittest.TestCase):
    def test_a_phrase_line_crossed_twice_reacts_once(self):
        d = director(128)
        d.section = "groove"
        d._phrase_start = 0.0
        d._phrase_idx = 0
        reacted = []
        d._next_scene = lambda *a, **k: reacted.append(d._beat)
        for beat in (10, 31, 33, 31.5, 33.5, 34, 64.5, 63.9, 64.2):
            d._beat = beat
            d._phrases()
        self.assertEqual(len(reacted), 2, reacted)          # (the lines at 32 and 64: once each)
        self.assertEqual(d._phrase_idx, 2)


class TheRequestReadsOnce(unittest.TestCase):
    def test_beats_hits_and_hats_are_read_once(self):
        class Racy(AudioAnalyzer):
            reads = 0

            @property
            def _beats(self):
                Racy.reads += 1
                return [time.monotonic() - 1.0] if Racy.reads == 1 else []     # (the audio thread swapped it)

            @_beats.setter
            def _beats(self, value):
                pass

        a = Racy()
        a._ensure_thread = lambda: None
        Racy.reads = 0
        snap = a.request()
        self.assertEqual(Racy.reads, 1)
        self.assertEqual(len(snap["beats_ago"]), 1)
        self.assertAlmostEqual(snap["since_beat"], snap["beats_ago"][-1])


class ThePulseKeepsItGentle(unittest.TestCase):
    def test_beats_four_times_a_second_swell_no_more_than_three(self):
        def swells(period):
            """How many separate swells (runs of rising light) there are per second."""
            mem, levels = {}, []
            for k in range(600):
                t = k / 100
                ago = [t - b for b in np.arange(0.0, t + 1e-9, period) if t - b < 2.0][-6:]
                a = dict(quiet(), silent=False, level=0.5, beats_ago=ago, since_beat=ago[-1] if ago else 99.0)
                levels.append(pulse.level(mem, 100 + t, a, 40))
            rising = [y > x + 1e-4 for x, y in zip(levels[200:], levels[201:])]
            return sum(1 for was, now in zip([False] + rising, rising) if now and not was) / 4.0

        self.assertLessEqual(swells(0.25), 3.0)      # (four beats a second: two swells)
        self.assertLessEqual(swells(0.30), 3.0)
        self.assertGreaterEqual(swells(0.5), 1.9)    # (an ordinary beat still swells every time)

    def test_a_normal_beat_is_untouched(self):
        a = dict(quiet(), silent=False, bass=0.0, level=0.5, beats_ago=[1.0, 0.5, 0.0], since_beat=0.0)
        self.assertAlmostEqual(pulse.level({}, 100.0, a, 40), 1.0)


if __name__ == "__main__":
    unittest.main()
