"""The genre AI gives a song one style: what the whole song sounds like so far, not its last seconds. A new
song (a pause, or the beat follower hearing another tempo) starts the verdict over; until it is in, the last
song's style stays. A model written out here: no real model, no sound device."""

import types
import unittest
from unittest import mock

import numpy as np

from glowstage import genre
from tests.test_genre_fixes import detector, loud

TECHNO = np.array([0.9, 0.9, 0.1], dtype=np.float32)       # (music, techno, rock)
ROCK = np.array([0.9, 0.1, 0.9], dtype=np.float32)
NEARLY = np.array([0.9, 0.5, 0.6], dtype=np.float32)       # rock ahead of techno, but not by 30%


class Playing:
    """A detector that is played a list of looks; `now` is the model's answer to the next one."""

    def __init__(self, audio=None):
        self.now = TECHNO
        self.det = detector(lambda wave: self.now)
        self.det.audio = audio

    def look(self, scores: np.ndarray, times: int = 1) -> list:
        """The style after each of `times` looks at sound the model scores as `scores`."""
        self.now = scores
        out = []
        for _ in range(times):
            self.det.look(loud())
            out.append(self.det._snap.get("style"))
        return out

    def pause(self) -> None:
        """Three seconds without sound."""
        with mock.patch.object(genre.time, "monotonic", side_effect=[100.0, 100.0, 103.0]):
            self.det.look(None)
            self.det.look(None)


class OneStyleForASong(unittest.TestCase):
    def test_a_songs_first_looks_give_no_verdict_yet(self):
        p = Playing()
        self.assertEqual(p.look(TECHNO, 4), [None, None, "techno", "techno"])
        self.assertEqual(genre.FIRST_LOOKS, 3)

    def test_an_intro_that_sounds_like_something_else_does_not_set_the_style(self):
        """One look of rock, then techno: the song is techno from its first verdict on."""
        p = Playing()
        self.assertEqual(p.look(ROCK, 1) + p.look(TECHNO, 4), [None, None, "techno", "techno", "techno"])

    def test_a_part_that_sounds_different_does_not_change_the_style(self):
        """Forty seconds of techno, then a part of twenty seconds the model hears as rock: with an average of
        the last 15 seconds the style changed; the song as a whole is still techno."""
        p = Playing()
        p.look(TECHNO, 20)
        self.assertEqual(set(p.look(ROCK, 10)), {"techno"})
        self.assertEqual(set(p.look(TECHNO, 10)), {"techno"})

    def test_a_song_that_really_is_something_else_changes_it(self):
        """Ten seconds heard as techno, then rock for the rest of the song: the style follows, once."""
        p = Playing()
        p.look(TECHNO, 5)
        seen = p.look(ROCK, 40)
        self.assertEqual(seen[-1], "rock")
        self.assertEqual(sum(a != b for a, b in zip(seen, seen[1:])), 1)
        self.assertGreater(seen.index("rock"), 3, "not on the first looks of it")

    def test_another_style_has_to_be_clearly_ahead(self):
        p = Playing()
        p.look(TECHNO, 3)
        self.assertEqual(set(p.look(NEARLY, 200)), {"techno"})


class TheNextSong(unittest.TestCase):
    def test_after_a_pause_the_last_songs_style_stays_until_the_new_verdict(self):
        p = Playing()
        p.look(TECHNO, 30)
        p.pause()
        self.assertEqual(p.look(ROCK, 4), ["techno", "techno", "rock", "rock"])

    def test_the_new_songs_first_verdict_needs_no_lead(self):
        """A new song is judged by itself: its best style counts, however close the last song's style is."""
        p = Playing()
        p.look(TECHNO, 30)
        p.pause()
        self.assertEqual(p.look(NEARLY, 3)[-1], "rock")

    def test_a_short_pause_is_the_same_song(self):
        p = Playing()
        p.look(TECHNO, 30)
        with mock.patch.object(genre.time, "monotonic", side_effect=[100.0, 100.0, 101.0]):
            p.det.look(None)
            p.det.look(None)
        self.assertEqual(set(p.look(ROCK, 4)), {"techno"})

    def test_the_beat_follower_hearing_another_song_starts_it_over(self):
        """Music that runs on without a pause, at another tempo: audio.song changes, and the verdict is the new
        song's own."""
        audio = types.SimpleNamespace(song=1)
        p = Playing(audio)
        p.look(TECHNO, 30)
        audio.song = 2
        self.assertEqual(p.look(ROCK, 4), ["techno", "techno", "rock", "rock"])
        self.assertEqual(set(p.look(ROCK, 20)), {"rock"})

    def test_a_song_change_heard_by_mistake_changes_nothing(self):
        """The beat follower thinks another song began in the middle of one: the song goes on sounding the
        same, so its style stays."""
        audio = types.SimpleNamespace(song=1)
        p = Playing(audio)
        p.look(TECHNO, 30)
        audio.song = 2
        self.assertEqual(set(p.look(TECHNO, 10)), {"techno"})

    def test_music_that_runs_on_unnoticed_is_still_followed(self):
        """No pause and no change of tempo, after an hour of techno: the average reaches back 90 seconds at
        most, so the next song's style is there within that time (and not after another hour)."""
        p = Playing()
        p.look(TECHNO, 1800)
        seen = p.look(ROCK, 60)
        self.assertEqual(seen[-1], "rock")
        self.assertLess(seen.index("rock"), genre.MEMORY_LOOKS)
        self.assertGreater(seen.index("rock"), 20)


class WhatTheShowSees(unittest.TestCase):
    def test_no_verdict_yet_says_so_and_is_not_nothing(self):
        """While a first song's first looks are in, the show is told the AI is listening (a style of None),
        which is not the same as no AI ({}): it keeps its style and doesn't guess from the tempo."""
        p = Playing()
        p.look(TECHNO, 1)
        snap = p.det._snap
        self.assertIsNone(snap["style"])
        self.assertEqual(snap["confidence"], 0.0)
        self.assertTrue(snap["top"])


if __name__ == "__main__":
    unittest.main()
