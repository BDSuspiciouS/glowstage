"""The beat follower (beat.py): the tempo and where the beats fall, held through a whole song.

Most tests feed BeatCore the two curves it listens to (how hard the kick's band and the snare's band come
in, a frame every 5.3 ms) straight from a drum pattern written out here; a few feed BeatTracker real sound."""

import unittest
from unittest import mock

import numpy as np

from glowstage import audio, beat

FR = beat.FR


def pattern(seconds: float, bpm: float, kicks=(0.0,), cracks=(), start: float = 0.0, every: int = 1,
            seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """The two curves of a drum pattern: a kick at each of `kicks` (places in the bar of `every` beats, in
    beats) and a snare or clap at each of `cracks` (place, loudness 0..1), the first bar starting at `start`
    seconds. A little noise under it, like real music has."""
    n = int(seconds * FR)
    rng = np.random.default_rng(seed)
    low, crack = rng.random(n) * 0.05, rng.random(n) * 0.5
    beat_frames = FR * 60 / bpm
    bars = int(seconds * bpm / 60 / every) + 2
    for b in range(-1, bars):
        for place in kicks:
            i = int(round(start * FR + (b * every + place) * beat_frames))
            if 0 <= i < n - 1:
                low[i] += 2.0
                low[i + 1] += 1.0
        for place, loud in cracks:
            i = int(round(start * FR + (b * every + place) * beat_frames)) - beat.CRACK_LEAD
            if 0 <= i < n - 1:
                crack[i] += 20.0 * loud
                crack[i + 1] += 10.0 * loud
    return low, crack


def run(core: beat.BeatCore, low: np.ndarray, crack: np.ndarray, silent: bool = False) -> None:
    for a, b in zip(low, crack):
        core.push(float(a), float(b), silent)


def bpm_of(core: beat.BeatCore) -> float:
    return 60 * FR / core.period if core.period else 0.0


def off_beat(core: beat.BeatCore, bpm: float, start: float = 0.0) -> float:
    """How far the grid is from the pattern's beats, in beats (-0.5..0.5)."""
    d = ((core.theta - start * FR) / (FR * 60 / bpm)) % 1.0
    return d - 1 if d > 0.5 else d


class Tempo(unittest.TestCase):
    def test_it_finds_the_tempo_of_a_kick_on_every_beat(self):
        for bpm in (72, 96, 124, 128, 140, 150):
            core = beat.BeatCore()
            run(core, *pattern(14, bpm, cracks=((1.0, 1.0),), every=2))
            self.assertAlmostEqual(bpm_of(core), bpm, delta=0.4, msg=bpm)
            self.assertLess(abs(off_beat(core, bpm)) * 60 / bpm, 0.012, bpm)       # (within 12 ms of the kick)
            self.assertGreater(core.trust, 0.5, bpm)

    def test_very_fast_music_is_counted_in_full_or_in_half(self):
        """Drum and bass at 174: counting it at 87 (as people nod to it) is as right. Either way a beat is on
        a kick."""
        core = beat.BeatCore()
        run(core, *pattern(14, 174, cracks=((1.0, 1.0),), every=2))
        self.assertLess(min(abs(bpm_of(core) - 174), abs(bpm_of(core) - 87)), 0.4)
        self.assertLess(abs(off_beat(core, 174)) * 60 / 174, 0.012)

    def test_the_tempo_is_never_read_above_190(self):
        for bpm in (200, 215, 230):
            core = beat.BeatCore()
            run(core, *pattern(10, bpm))
            self.assertLessEqual(bpm_of(core), 190.0 + 1e-6, bpm)
            self.assertGreater(bpm_of(core), 0.0)

    def test_a_groove_that_thins_out_is_not_half_the_tempo(self):
        """A kick and a snare on every beat, then only a kick every two beats: the song didn't slow down."""
        full = pattern(20, 128, kicks=(0.0, 1.0), cracks=((1.0, 1.0),), every=2)
        thin = pattern(30, 128, kicks=(0.0,), cracks=((0.0, 0.3),), every=2, start=0.0, seed=2)
        core = beat.BeatCore()
        run(core, *full)
        self.assertAlmostEqual(bpm_of(core), 128, delta=0.4)
        # (the thin part goes on in the same count: 20 s at 128 is a whole number of bars and a bit)
        shift = (20 * FR) % (2 * FR * 60 / 128)
        low, crack = pattern(30 + 2, 128, kicks=(0.0,), cracks=((0.0, 0.3),), every=2, seed=2)
        cut = int(round(shift))
        run(core, low[cut:cut + len(thin[0])], crack[cut:cut + len(thin[0])])
        self.assertAlmostEqual(bpm_of(core), 128, delta=0.4)

    def test_another_tempo_has_to_last(self):
        """A bar or two at another pace (a fill, a triplet run) doesn't change the tempo; a new song's does."""
        core = beat.BeatCore()
        run(core, *pattern(20, 124, cracks=((1.0, 1.0),), every=2))
        songs = core.songs
        run(core, *pattern(2, 100, seed=3))
        self.assertAlmostEqual(bpm_of(core), 124, delta=0.5)
        self.assertEqual(core.songs, songs)
        run(core, *pattern(40, 100, cracks=((1.0, 1.0),), every=2, seed=4))
        self.assertAlmostEqual(bpm_of(core), 100, delta=0.5)
        self.assertEqual(core.songs, songs + 1, "music that runs on at another tempo is the next song")


class WhereTheBeatIs(unittest.TestCase):
    def test_the_grid_is_on_the_kick_when_the_offbeat_is_as_loud(self):
        """House: a kick on every beat, a clap on two and four, and an open hat on every offbeat that is as
        loud as the clap. The beat is where the kick is."""
        for start in (0.0, 0.13, 0.31):
            low, crack = pattern(30, 126, kicks=(0.0, 1.0), cracks=((1.0, 1.0), (0.5, 1.0), (1.5, 1.0)), every=2,
                                 start=start)
            core = beat.BeatCore()
            run(core, low, crack)
            self.assertLess(abs(off_beat(core, 126, start)), 0.04, start)

    def test_a_grid_on_the_offbeat_moves_over(self):
        """An intro of offbeat claps alone puts the grid on them; when the kick comes in, the grid moves to it
        and stays there."""
        bpm = 124
        intro = pattern(8, bpm, kicks=(), cracks=((0.5, 1.0),))
        core = beat.BeatCore()
        run(core, *intro)
        low, crack = pattern(48, bpm, kicks=(0.0,), cracks=((0.5, 0.6),), seed=5)
        cut = int(8 * FR)
        seen = []
        for a, b in zip(low[cut:], crack[cut:]):
            core.push(float(a), float(b), False)
            seen.append(abs(off_beat(core, bpm)))
        seen = np.array(seen)
        on = np.nonzero(seen < 0.05)[0]
        self.assertTrue(len(on), "the grid never got onto the kick")
        self.assertLess(on[0] / FR, 20.0, "within 20 s of the kick coming in")
        self.assertLess(seen[on[0]:].max(), 0.08, "and it stays there")

    def test_a_break_does_not_move_the_grid(self):
        """The kick drum goes away for 20 s while claps and a snare roll fall anywhere: the grid runs on, and the
        kick comes back on it."""
        bpm = 128
        low, crack = pattern(60, bpm, kicks=(0.0,), cracks=((1.0, 1.0),), every=2)
        a, b = int(24 * FR), int(44 * FR)
        rng = np.random.default_rng(7)
        low[a:b] = rng.random(b - a) * 0.05
        crack[a:b] = rng.random(b - a) * 0.5
        for i in range(a, b, int(0.31 * FR)):         # (claps at a pace that isn't the song's)
            crack[i] += 14.0
        core = beat.BeatCore()
        run(core, low[:a], crack[:a])
        before = (bpm_of(core), core.jumps)
        self.assertGreater(core.trust, 0.8)
        worst = 0.0
        for i in range(a, len(low)):
            core.push(float(low[i]), float(crack[i]), False)
            worst = max(worst, abs(off_beat(core, bpm)))
        self.assertLess(worst * 60 / bpm, 0.02, "never more than 20 ms off, in the break or after it")
        self.assertAlmostEqual(bpm_of(core), before[0], delta=0.2)
        self.assertEqual(core.jumps, before[1])

    def test_it_is_not_sure_before_it_has_heard_a_beat(self):
        core = beat.BeatCore()
        rng = np.random.default_rng(3)
        run(core, rng.random(int(6 * FR)) * 0.05, rng.random(int(6 * FR)) * 0.5)     # (noise: no beat in it)
        self.assertLess(core.trust, 0.5)


class Songs(unittest.TestCase):
    def test_three_seconds_of_silence_start_a_new_song(self):
        core = beat.BeatCore()
        run(core, *pattern(12, 100))
        self.assertAlmostEqual(bpm_of(core), 100, delta=0.4)
        songs = core.songs
        n = int(3.2 * FR)
        run(core, np.zeros(n), np.zeros(n), silent=True)
        self.assertEqual(core.songs, songs + 1)
        self.assertIsNone(core.period, "nothing of the last song is kept")
        run(core, *pattern(8, 140, seed=9))
        self.assertAlmostEqual(bpm_of(core), 140, delta=0.5, msg="the next song's tempo within seconds")

    def test_a_short_pause_is_the_same_song(self):
        core = beat.BeatCore()
        run(core, *pattern(12, 100))
        songs = core.songs
        n = int(1.5 * FR)
        run(core, np.zeros(n), np.zeros(n), silent=True)
        self.assertEqual(core.songs, songs)
        self.assertAlmostEqual(bpm_of(core), 100, delta=0.4)
        run(core, *pattern(4, 100, seed=6))            # (and it plays on)
        self.assertEqual(core.songs, songs)


def drums(seconds: float, bpm: float, start: float = 0.5) -> np.ndarray:
    """Real sound: a kick (a 60 Hz thump) on every beat and a clap (a burst of noise around 2 kHz) on every
    second one, the first kick at `start` seconds."""
    n = int(seconds * beat.RATE)
    out = np.zeros(n, dtype=np.float32)
    rng = np.random.default_rng(11)
    t = np.arange(int(0.12 * beat.RATE)) / beat.RATE
    kick = (np.sin(2 * np.pi * 60 * t) * np.exp(-t / 0.03)).astype(np.float32)
    burst = rng.standard_normal(int(0.05 * beat.RATE)).astype(np.float32)
    burst = np.diff(burst, prepend=0.0) * np.exp(-np.arange(len(burst)) / (0.012 * beat.RATE))    # (mostly highs)
    step = 60 / bpm
    k = 0
    while start + k * step < seconds - 0.2:
        i = int(round((start + k * step) * beat.RATE))
        out[i:i + len(kick)] += 0.5 * kick
        if k % 2:
            out[i:i + len(burst)] += 0.15 * burst.astype(np.float32)
        k += 1
    return out


class FromSound(unittest.TestCase):
    """BeatTracker: the curves from real sound, and the beat on the PC's clock."""

    BPM, START = 120.0, 0.5

    @classmethod
    def setUpClass(cls):
        cls.sound = drums(14, cls.BPM, cls.START)

    def feed(self, block: int = 1024, late=None, t0: float = 100.0) -> beat.BeatTracker:
        """The sound in blocks; each arrives when it ends (the stream began at t0), plus `late(k)` seconds."""
        tr = beat.BeatTracker()
        for k, i in enumerate(range(0, len(self.sound) - block + 1, block)):
            now = t0 + (i + block) / beat.RATE + (late(k) if late else 0.0)
            tr.feed(self.sound[i:i + block], now)
        return tr

    def kick_error(self, at: float, t0: float = 100.0) -> float:
        """Seconds from the nearest kick to a beat given at `at`."""
        step = 60 / self.BPM
        d = (at - t0 - self.START) % step
        return d - step if d > step / 2 else d

    def test_the_beats_are_where_the_kicks_are(self):
        tr = self.feed()
        bpm, sure, at = tr.read()
        self.assertAlmostEqual(bpm, self.BPM, delta=0.3)
        self.assertGreater(sure, 0.5)
        # (a beat is given LATE after the frame its kick comes in: see BeatTracker.read)
        self.assertAlmostEqual(self.kick_error(at), beat.LATE, delta=0.012)

    def test_nothing_is_known_before_any_sound(self):
        self.assertEqual(beat.BeatTracker().read(), (0.0, 0.0, None))
        tr = beat.BeatTracker()
        tr.feed(np.zeros(1024, dtype=np.float32), 5.0, quiet=True)
        self.assertEqual(tr.read(), (0.0, 0.0, None))

    def test_a_late_block_does_not_move_a_beat(self):
        """Blocks arrive up to 40 ms late, some in bursts (three at once): the beats stay where they are."""
        on_time = self.feed().read()[2]
        rng = np.random.default_rng(5)
        delays = rng.random(4000) * 0.04
        delays[::7] = 0.0                                    # (now and then one is on time)
        late = self.feed(late=lambda k: float(delays[k])).read()[2]
        step = 60 / self.BPM
        d = (late - on_time) % step
        self.assertLess(min(d, step - d), 0.004)
        burst = self.feed(late=lambda k: (2 - k % 3) * 1024 / beat.RATE).read()[2]
        d = (burst - on_time) % step
        self.assertLess(min(d, step - d), 0.004)

    def test_blocks_of_any_size_give_the_same_beat(self):
        a, b = self.feed(1024).read(), self.feed(480).read()
        self.assertAlmostEqual(a[0], b[0], delta=0.2)
        step = 60 / self.BPM
        d = (a[2] - b[2]) % step
        self.assertLess(min(d, step - d), 0.006)

    def test_a_stream_that_stood_still_starts_its_clock_over(self):
        """The sound stops arriving for ten seconds (the device slept): the beats are on the clock again at once,
        not ten seconds in the past."""
        tr = beat.BeatTracker()
        half = len(self.sound) // 2 // 1024 * 1024
        for i in range(0, half, 1024):
            tr.feed(self.sound[i:i + 1024], 100.0 + (i + 1024) / beat.RATE)
        for i in range(half, len(self.sound) - 1023, 1024):
            tr.feed(self.sound[i:i + 1024], 110.0 + (i + 1024) / beat.RATE)
        at = tr.read()[2]
        end = 110.0 + len(self.sound) / beat.RATE
        self.assertLess(abs(at - end), 60 / self.BPM, "the grid's beat nearest to now, on the clock of now")
        self.assertAlmostEqual(self.kick_error(at, t0=110.0), beat.LATE, delta=0.012)


class InTheAnalysis(unittest.TestCase):
    """AudioAnalyzer hands the tempo and the grid to the light show. Sound written out here, fed block by
    block with the clock held by the test: no sound device is opened."""

    def setUp(self):
        self.a = audio.AudioAnalyzer()
        self.a._ensure_thread = lambda: None          # (request() would start listening to the PC)
        self.clock = 100.0
        patch = mock.patch.object(audio.time, "monotonic", lambda: self.clock)
        patch.start()
        self.addCleanup(patch.stop)

    def hear(self, sound: np.ndarray) -> None:
        for i in range(0, len(sound) - audio.BLOCK + 1, audio.BLOCK):
            self.clock += audio.BLOCK / beat.RATE
            self.a._analyze(np.repeat(sound[i:i + audio.BLOCK, None], 2, axis=1))

    def music(self, seconds: float = 12.0) -> np.ndarray:
        pad = 0.02 * np.sin(2 * np.pi * 220 * np.arange(int(seconds * beat.RATE)) / beat.RATE)
        return drums(seconds, 120.0, 0.5) + pad.astype(np.float32)        # (a chord under the drums)

    def test_it_carries_the_tempo_and_the_grid(self):
        self.hear(self.music())
        snap = self.a.request()
        self.assertFalse(snap["silent"])
        self.assertAlmostEqual(snap["bpm"], 120.0, delta=0.4)
        self.assertGreaterEqual(snap["grid_conf"], 0.5)
        # grid_ago: seconds since the grid's last beat; the kicks are at 100.5, 101.0, ... (and LATE, see beat.py)
        err = (snap["grid_ago"] - (self.clock - 100.5 - beat.LATE)) % 0.5
        self.assertLess(min(err, 0.5 - err), 0.015)
        self.clock += 0.2                              # (between two blocks of sound the grid runs on)
        later = self.a.request()["grid_ago"]
        self.assertAlmostEqual((later - snap["grid_ago"]) % (60 / snap["bpm"]), 0.2, delta=0.001)

    def test_silence_has_no_grid_and_then_another_song_begins(self):
        self.hear(self.music())
        song = self.a.song
        self.hear(np.zeros(int(3.5 * beat.RATE), dtype=np.float32))
        snap = self.a.request()
        self.assertTrue(snap["silent"])
        self.assertIsNone(snap["grid_ago"])
        self.assertEqual(self.a.song, song + 1)
        self.assertEqual(snap["bpm"], 0.0, "the last song's tempo is not the next one's")

    def test_a_beat_finder_that_fails_is_started_over_and_said_once(self):
        self.hear(self.music(2.0))
        first = self.a._tracker
        with mock.patch.object(beat.BeatTracker, "feed", side_effect=RuntimeError("broken")):
            with self.assertLogs(audio.log, level="ERROR") as cm:
                self.hear(self.music(1.0))
        self.assertEqual(len(cm.output), 1)
        self.assertIsNot(self.a._tracker, first)
        snap = self.a.request()
        self.assertEqual((snap["bpm"], snap["grid_ago"], snap["grid_conf"]), (0.0, None, 0.0))
        self.assertGreater(snap["level"], 0.0, "the rest of the analysis goes on")
        self.hear(self.music())                        # (and it finds the beat again)
        self.assertAlmostEqual(self.a.request()["bpm"], 120.0, delta=0.4)


if __name__ == "__main__":
    unittest.main()
