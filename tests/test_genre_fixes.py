"""The genre AI must never take the light show down with it: a model that fails, scores that
aren't numbers, a sound side that raises."""

import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from glowstage import genre

NAMES = ["Music", "Techno", "Rock music"]


def make_model(scores):
    m = genre.labels(NAMES, {"techno": {"Techno": 1.0}, "rock": {"Rock music": 1.0}}, "Music")
    m.name, m.window, m.scores = "fake", 2.0, scores
    return m


def loud(n=96000):
    return (0.1 * np.sin(np.arange(n) * 0.05)).astype(np.float32)


def detector(scores, cls=genre.GenreDetector):
    with mock.patch.object(genre, "MODEL", Path(__file__)), mock.patch.object(genre, "CLASS_MAP", Path(__file__)):
        det = cls(None)
    det._model = make_model(scores)
    return det


class ScoresThatAreNotNumbers(unittest.TestCase):
    def test_one_nan_does_not_poison_the_running_average(self):
        good = np.array([0.9, 0.9, 0.1], dtype=np.float32)
        answers = [good, np.array([np.nan, 0.5, 0.1], dtype=np.float32), good, good]
        det = detector(lambda wave: answers.pop(0))
        with self.assertLogs(genre.log, level="WARNING"):
            for _ in range(4):          # (a song's style counts from its third good look on)
                det.look(loud())
        self.assertEqual(det._snap["style"], "techno")
        self.assertTrue(np.all(np.isfinite(det._ema)))


class FailingModel(unittest.TestCase):
    def test_a_failing_model_is_logged_once_and_the_old_verdict_goes(self):
        good = np.array([0.9, 0.9, 0.1], dtype=np.float32)
        calls = []

        def scores(wave):
            calls.append(1)
            if len(calls) <= 3:
                return good
            raise RuntimeError("broken model")

        det = detector(scores)
        for _ in range(3):
            det.look(loud())
        self.assertEqual(det._snap["style"], "techno")
        with self.assertLogs(genre.log, level="WARNING") as cm:
            for _ in range(6):
                det.look(loud())
        self.assertEqual(len(cm.output), 1)
        self.assertEqual(det._snap, {})     # (the show falls back to its own guess)

    def test_a_model_of_the_wrong_shape_does_not_end_the_thread(self):
        det = detector(lambda wave: np.array([0.9, 0.9], dtype=np.float32))   # (3 labels expected)
        with self.assertLogs(genre.log, level="WARNING"):
            det.look(loud())        # (raised out of look() before)
        self.assertEqual(det._snap, {})

    def test_a_sound_side_that_raises_does_not_end_the_thread(self):
        class Audio:
            n = 0

            def recent(self, seconds):
                Audio.n += 1
                if Audio.n < 3:
                    raise OSError("device gone")
                return None

        det = detector(lambda wave: np.zeros(3, dtype=np.float32))
        det.audio = Audio()
        det._wanted_until = 1e12
        sleeps = []

        def sleep(_):
            sleeps.append(1)
            if len(sleeps) > 4:
                raise SystemExit

        with mock.patch.object(genre.time, "sleep", sleep), mock.patch.object(det, "_load", return_value=det._model):
            with self.assertLogs(genre.log, level="WARNING"), self.assertRaises(SystemExit):
                det._run()
        self.assertGreaterEqual(Audio.n, 4)     # (it kept asking after the first failures)


class ModelNameWhileReleased(unittest.TestCase):
    def test_the_name_survives_the_model_being_let_go_in_between(self):
        model = make_model(None)

        class Racing(genre.GenreDetector):
            reads = 0

            @property
            def _model(self):
                Racing.reads += 1
                return model if Racing.reads == 1 else None

            @_model.setter
            def _model(self, value):
                pass

        racing = detector(None, Racing)
        Racing.reads = 0
        self.assertEqual(racing.model_name, "fake")


if __name__ == "__main__":
    unittest.main()
