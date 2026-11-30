"""Lights that keep dropping off: how often each light stopped answering in the last 24 hours.

A light that goes away and comes back again and again (a Wi-Fi bulb with a weak signal, a WLED
strip whose address keeps changing, a USB device on a bad port) looks fine most of the time, so
nobody finds out why the light show stutters or a schedule was missed. Home and Check my setup
say so from 3 drops in 24 hours, with advice that fits the kind of light.

Kept in memory only: nothing is saved and nothing is sent anywhere; it starts again with the app.

A drop is counted once per real change from answering to not answering (`Device.online` goes
True to False: the one place that tells, see devices/base.py), not per failed frame or retry: a
light that stays gone and is retried every 15 seconds is one drop. What isn't the light's fault is
left out:
  * drops while Windows is asleep, and for a minute after it wakes up (USB devices and Wi-Fi come
    back one by one then). Windows tells the app about sleep and wake (away.py); where it doesn't
    (a PC that sleeps without saying), a gap of more than 45 seconds between two looks of the
    15-second monitor counts as a sleep that just ended.
  * several lights dropping within a few seconds of each other (3 or more within 5 seconds: the
    router restarted, the bridge lost power, OpenRGB was closed). The ones counted a moment before
    the third are taken back, so one event never counts for each light.
Counting costs nothing per frame: it happens only at the moment a light changes to not answering,
under one short lock that nothing else is done under.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

WINDOW = 24 * 3600        # seconds a drop counts for
TROUBLE = 3               # drops in the window from which Home and Check my setup say something
KEEP = 500                # most drops kept per light (one that drops every 15 seconds doesn't grow without end)
RESUME_GRACE = 60.0       # seconds after Windows wakes up that drops aren't counted
BURST_SECONDS = 5.0       # lights that drop within this many seconds of each other ...
BURST_LIGHTS = 3          # ... when this many of them did, it is one event (the network, a bridge), not each light
LOOK_GAP = 45.0           # seconds between two looks of the 15-second monitor that mean the PC was asleep


class DropLog:
    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()           # a leaf lock: nothing else is taken or called while it is held
        self._drops: dict[str, deque[float]] = {}
        self._recent: deque[tuple[float, str]] = deque()    # the drops of the last BURST_SECONDS, whoever's
        self._asleep = False
        self._quiet_until = 0.0                  # no counting before this time (just woke up)
        self._burst_until = 0.0                  # an event of many lights at once is still going on
        self._looked = clock()

    # ---- what happens ------------------------------------------------------------------

    def record(self, dev_id: str) -> bool:
        """A light went from answering to not answering. True when it was counted."""
        with self._lock:
            now = self._clock()          # (read under the lock: the times of one light never come out of order)
            if self._asleep or now < self._quiet_until or now < self._burst_until:
                return False
            while self._recent and now - self._recent[0][0] > BURST_SECONDS:
                self._recent.popleft()
            self._recent.append((now, dev_id))
            if len({i for _, i in self._recent} | {dev_id}) >= BURST_LIGHTS:
                # Not one light's trouble: take back the ones counted for this same moment.
                for t, i in self._recent:
                    mine = self._drops.get(i)
                    if mine is not None and t in mine:
                        mine.remove(t)
                self._recent.clear()
                self._burst_until = now + BURST_SECONDS
                return False
            mine = self._drops.setdefault(dev_id, deque(maxlen=KEEP))
            mine.append(now)
            self._prune(mine, now)
            return True

    def sleeping(self, asleep: bool) -> None:
        """Windows says the PC goes to sleep (True) or woke up (False)."""
        with self._lock:
            now = self._clock()
            self._asleep = bool(asleep)
            if not asleep:
                self._quiet_until = max(self._quiet_until, now + RESUME_GRACE)
                self._looked = now

    def look(self) -> None:
        """Called every 15 seconds by the monitor: a long gap since the last time means the PC slept
        without Windows saying so, so what just dropped isn't counted."""
        with self._lock:
            now = self._clock()
            if now - self._looked > LOOK_GAP:
                self._quiet_until = max(self._quiet_until, now + RESUME_GRACE)
            self._looked = now

    def forget(self, dev_id: str) -> None:
        """The light was removed from Glowstage: its count goes with it."""
        with self._lock:
            self._drops.pop(dev_id, None)
            self._recent = deque(x for x in self._recent if x[1] != dev_id)

    # ---- what is asked -----------------------------------------------------------------

    @staticmethod
    def _prune(mine: deque, now: float) -> None:
        while mine and now - mine[0] >= WINDOW:
            mine.popleft()

    def times(self, dev_id: str) -> list[float]:
        """When this light dropped in the last 24 hours, oldest first."""
        with self._lock:
            now = self._clock()
            mine = self._drops.get(dev_id)
            if mine is None:
                return []
            self._prune(mine, now)
            return list(mine)

    def count(self, dev_id: str) -> int:
        return len(self.times(dev_id))

    def trouble(self, dev_id: str) -> dict | None:
        """What Home and Check my setup say about a light that dropped TROUBLE times or more in the
        last 24 hours, else None: {"count", "last" (when), "today" (all of them since midnight),
        "until" (when the count falls below TROUBLE if it doesn't drop again)}."""
        times = self.times(dev_id)
        if len(times) < TROUBLE:
            return None
        midnight = time.mktime(time.localtime(self._clock())[:3] + (0, 0, 0, 0, 0, -1))
        return {"count": len(times), "last": times[-1], "today": times[0] >= midnight,
                "until": times[len(times) - TROUBLE] + WINDOW}
