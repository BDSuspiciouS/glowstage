"""The light show's clock runs on the beat follower's grid (beat.py): its tempo at once, its beats in every
part of a song, and the lights pulse on the clock only once that grid is sure. And the style waits for the
genre AI's verdict on a song instead of guessing in between."""

from __future__ import annotations

import copy
import random
import unittest

from glowstage import show
from glowstage.audio import quiet
from glowstage.show import ShowDirector

FPS = 50


class _Genre:
    error = ""
    model_name = ""

    def __init__(self, snap: dict):
        self.snap = snap

    def request(self) -> dict:
        return dict(self.snap)


VERDICT = {"style": "edm", "top": [], "mood": None, "confidence": 0.9}
LISTENING = {"style": None, "top": [("Techno", 0.4)], "mood": None, "confidence": 0.0}     # no verdict on this song yet
NO_AI: dict = {}


def director(snap: dict = VERDICT, bpm: float = 128.0) -> ShowDirector:
    d = ShowDirector(_Genre(snap))
    d._rng = random.Random(5)
    d.bpm = bpm
    return d


def play(d: ShowDirector, seconds: float, bpm: float, first_beat: float = 10.13, start: float = 10.0,
         grid: bool = True, sure: float = 0.9, kicks: bool = False, said_bpm: float | None = None) -> list:
    """Music with a beat every 60/bpm seconds from `first_beat` on, for `seconds` from `start`: the frames the
    director gives, with (now, frame) each. `grid`: the beat follower gives its grid (with `sure` as its trust);
    `kicks`: single kick drums are heard on the beats too."""
    step = 60 / bpm
    out = []
    for i in range(int(seconds * FPS)):
        now = start + i / FPS
        since = (now - first_beat) % step
        a = dict(quiet(), silent=False, level=0.6, rms=0.3, bass=0.6, mid=0.4, treble=0.3, bass_raw=0.8,
                 high_raw=0.2, bpm=said_bpm or bpm, bpm_conf=0.9,
                 grid_ago=since if grid else None, grid_conf=sure if grid else 0.0)
        if kicks and now >= first_beat:
            a.update(beats_ago=[since], since_beat=since)
        out.append((now, copy.copy(d.update(a, now))))       # (the director hands out one frame, changed in place)
    return out


def off_beat(d: ShowDirector, now: float, bpm: float, first_beat: float = 10.13) -> float:
    """How far the clock is from the music's beats, in beats (-0.5..0.5)."""
    err = (d._beat - (now - first_beat) * bpm / 60) % 1
    return err - 1 if err > 0.5 else err


class TheClock(unittest.TestCase):
    def test_it_takes_the_tempo_at_once(self):
        d = director(bpm=128.0)
        play(d, 0.1, 96.0)
        self.assertEqual(d.bpm, 96.0)

    def test_it_keeps_its_tempo_while_none_is_known(self):
        d = director(bpm=128.0)
        d.update(dict(quiet(), silent=False, level=0.6, rms=0.3), 10.0)
        self.assertEqual(d.bpm, 128.0)

    def test_it_runs_on_the_grid(self):
        for bpm in (84.0, 128.0, 174.0):
            d = director(bpm=bpm)
            frames = play(d, 4.0, bpm)
            self.assertLess(abs(off_beat(d, frames[-1][0], bpm)), 0.03, bpm)

    def test_it_stays_on_the_grid_in_a_break_and_a_build_up(self):
        """The beat follower holds its grid through a break by itself, so the clock follows it there as well
        (it used to run free in a break and come back a little off at the drop)."""
        for section in ("break", "build", "gap", "calm"):
            d = director()
            play(d, 3.0, 128.0)
            d._beat += 0.3                      # (knocked off the grid)
            d.section = section
            now = 13.0
            for i in range(2 * FPS):
                now = 13.0 + i / FPS
                d.section = section
                d._clock(dict(quiet(), silent=False, bpm=128.0, grid_ago=(now - 10.13) % (60 / 128), grid_conf=0.9),
                         now, 1 / FPS)
            self.assertLess(abs(off_beat(d, now, 128.0)), 0.03, section)

    def test_without_a_grid_it_goes_by_the_kick_drums(self):
        """A clock that is a fifth of a beat off comes back onto the kicks (one that is nearer the offbeat
        doesn't: a kick there is taken for an offbeat one)."""
        d = director()
        play(d, 3.0, 128.0, kicks=True)
        d._beat += 0.2
        frames = play(d, 6.0, 128.0, start=13.0, grid=False, kicks=True)
        self.assertLess(abs(off_beat(d, frames[-1][0], 128.0)), 0.06)

    def test_without_a_grid_a_kick_in_a_break_moves_nothing(self):
        d = director()
        d.section = "break"
        d._last_kick = 0.0
        before = d._beat
        d._clock(dict(quiet(), silent=False, bpm=128.0, beats_ago=[0.0], since_beat=0.0), 20.0, 0.0)
        self.assertEqual(d._beat, before)

    def test_silence_moves_nothing(self):
        d = director()
        before = d._beat
        d._clock(dict(quiet(), grid_ago=0.2, grid_conf=0.9, bpm=128.0), 20.0, 0.0)
        self.assertEqual(d._beat, before)


class PulsingOnTheClock(unittest.TestCase):
    """The lights pulse on the clock once the grid is sure and the clock is on it: the pulse then comes LEAD
    seconds before the beat, so the light is up when the beat sounds. Until then they pulse on the kick drums
    themselves, as they are heard."""

    STEP = 60 / 128

    def top_to_beat(self, **how) -> float:
        """Seconds from the top of the pulse to the beat after it."""
        d = director()
        d.style_id = "edm"
        self.assertNotIn(show.STYLES["edm"].pump, ("kick", "none"))
        frames = play(d, 6.0, 128.0, kicks=True, **how)
        top = max(frames[-FPS:], key=lambda nf: nf[1].pump)
        self.assertGreater(top[1].pump, 0.75)
        return (10.13 - top[0]) % self.STEP

    def assertOnTheKick(self, to_beat: float) -> None:
        self.assertLess(min(to_beat, self.STEP - to_beat), 0.025)       # (within a frame after the kick)

    def test_a_sure_grid_puts_the_pulse_on_the_clock(self):
        self.assertTrue(show.LEAD - 0.03 < self.top_to_beat(sure=0.9) < show.LEAD + 0.01)
        self.assertTrue(show.LEAD - 0.03 < self.top_to_beat(sure=show.GRID_SURE) < show.LEAD + 0.01)

    def test_an_unsure_grid_leaves_it_on_the_kicks(self):
        self.assertOnTheKick(self.top_to_beat(sure=show.GRID_SURE - 0.1))
        self.assertOnTheKick(self.top_to_beat(grid=False))

    def test_how_clear_the_beat_sounds_is_not_how_sure_the_grid_is(self):
        """bpm_conf (how clearly the sound repeats, 0.9 here) used to decide this; a clear beat whose place
        isn't known yet must not pulse on the clock."""
        self.assertOnTheKick(self.top_to_beat(sure=0.0))


class TheStyleWaitsForTheVerdict(unittest.TestCase):
    def test_no_guess_while_the_ai_has_no_verdict_yet(self):
        """Ten seconds at 95 beats a minute: without AI that is guessed to be hip-hop; while the AI is
        listening to the song's first seconds, the style stays as it is."""
        d = director(LISTENING)
        play(d, 10.0, 95.0)
        self.assertEqual((d.style_id, d._pending_style), ("edm", None))

    def test_without_ai_the_tempo_still_gives_a_guess(self):
        d = director(NO_AI)
        play(d, 10.0, 95.0)
        self.assertIn("hiphop", (d.style_id, d._pending_style))

    def test_a_verdict_is_followed(self):
        d = director(dict(VERDICT, style="hiphop"))
        play(d, 1.0, 95.0)
        self.assertIn("hiphop", (d.style_id, d._pending_style))


if __name__ == "__main__":
    unittest.main()
