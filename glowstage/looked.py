"""An answer from the disk or the network that is kept for a while, for whoever asks all the time (the window asks every second)."""

from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)

WAIT = 0.25      # seconds a question waits for a look that is under way; after that it gets the answer from before


class Looked:
    """`look` gives the answer and may take seconds: a disk that is busy, a virus scanner that holds the file, a network
    without a way out. It runs on a thread of its own, one at a time, and never makes whoever asks wait longer than `wait`:
    meanwhile they get the last answer (`first` before there is one). Asked again when the answer is `every` seconds old."""

    def __init__(self, look, first, every: float, name: str, wait: float = WAIT):
        self._look, self._answer, self._every, self._name, self._wait = look, first, every, name, wait
        self._lock = threading.Lock()
        self._looking: threading.Event | None = None      # set when the look that is under way is done
        self._at: float | None = None                     # when the last look was done
        self.known = False                                # a look has given an answer (else it is still `first`)

    def get(self):
        with self._lock:
            old = self._at is None or time.monotonic() - self._at >= self._every
            if not old or self._looking:
                return self._answer
            done = self._looking = threading.Event()
            threading.Thread(target=self._run, args=(done,), name=self._name, daemon=True).start()
        done.wait(self._wait)
        with self._lock:
            return self._answer

    def again(self) -> None:
        """What the look goes by has changed: the next question looks again, and a look that began before has no say."""
        with self._lock:
            self._looking = self._at = None

    def _run(self, done: threading.Event) -> None:
        found = failed = None
        try:
            found = self._look()
        except Exception as e:
            failed = e
            log.debug("%s: couldn't look: %s", self._name, e)
        with self._lock:
            if self._looking is done:
                self._looking, self._at = None, time.monotonic()
                if failed is None:
                    self._answer, self.known = found, True
        done.set()
