"""The focus and sleep timers on your keyboard (Setup → App, "Show my timers on F1 to F12").

While the focus timer or the sleep timer runs, the F-keys of a per-key keyboard show how much of it
is left: F1 to F12 lit at the start, emptying from F12 towards F1 as the minutes go, the last key lit
as far as its part is left. Warm white while you work, the focus timer's soft green during a break
(a soft sky blue with "Color-blind friendly signals" on, signals.py), amber for the sleep timer
(which fades the keyboard out with the rest, and the keys with it). When both run, the focus timer
is shown. When neither runs but a countdown does (countdown.py), the one that ends first is shown,
in its own orange. When no timer runs the keys simply show the keyboard's own look.

The keys are found and drawn the way volume.py shows the volume on the number row (and lockkeys.py
Caps Lock): on top of any look in every frame, and for a keyboard that shows a plain color by sending
it its color again whenever the bar has moved enough to see (a small thread looks once a second,
only while a timer runs and the setting is on).
"""

from __future__ import annotations

import logging
import threading
import time

from . import signals
from .colors import RGB, hex_to_rgb, scale
from .countdown import COLOR as COUNTDOWN_COLOR
from .focus import BREAK_COLOR
from .lockkeys import find_leds
from .volume import bar

log = logging.getLogger(__name__)

POLL = 1.0              # seconds between two looks at the timers
STEPS = 48              # the bar is redrawn on a plain-color keyboard when it moves by 1/STEPS
WORK: RGB = (255, 206, 150)       # focus, working: a warm white
BREAK: RGB = hex_to_rgb(BREAK_COLOR)
SLEEP: RGB = (255, 120, 20)        # the sleep timer: amber
COUNTDOWN: RGB = hex_to_rgb(COUNTDOWN_COLOR)      # a countdown: its own orange

# The F-row in the order it fills: key -> (virtual key, OpenRGB names, Razer grid spot (row, column)).
ROW = tuple(f"F{i}" for i in range(1, 13))
VKS = {k: 0x6F + i for i, k in enumerate(ROW, 1)}           # VK_F1 = 0x70
NAMES = {k: (k,) for k in ROW}
SPOTS = {k: (0, 2 + i) for i, k in enumerate(ROW, 1)}       # Chroma's grid: F1 at column 3, F12 at 14
MIN_KEYS = 10           # a keyboard needs most of the row to show a bar on it


def row_leds(dev) -> list[int]:
    """The pixels of this light's F-keys, F1 to F12; [] when it doesn't have (most of) them."""
    found = find_leds(dev, VKS, NAMES, SPOTS)
    keys = [found[k] for k in ROW if k in found]
    return keys if len(keys) >= MIN_KEYS else []


def left_of(start: float, end: float, now: float) -> float:
    """How much of a timer from `start` to `end` is left at `now`, 0 to 1."""
    span = end - start
    if span <= 0:
        return 0.0
    return max(0.0, min(1.0, (end - now) / span))


class TimerKeys:
    def __init__(self, manager, clock=time.time):
        self.m = manager
        self.clock = clock
        self._shown: tuple | None = None        # what the plain-color keyboards were last sent
        self._known: dict[str, tuple] = {}       # light id -> (what it was made of, its keys)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()

    # ---- the setting --------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("timer_keys"))

    # ---- which lights ---------------------------------------------------------------------

    def leds(self, dev) -> list[int]:
        """row_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, row_leds(dev))
        return hit[1]

    def keyboards(self, online: bool = True) -> list:
        """The lights that have the F-row."""
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and self.leds(d)]

    # ---- the timers ---------------------------------------------------------------------

    def now_showing(self, now: float | None = None) -> tuple[RGB, float] | None:
        """(color, part left) of the timer the keys show now; None when none runs (or it's off)."""
        if not self.enabled():
            return None
        now = self.clock() if now is None else now
        focus = getattr(self.m, "focus", None)
        if focus is not None and getattr(focus, "phase", ""):
            minutes = focus.work if focus.phase == "work" else focus.rest
            color = WORK if focus.phase == "work" else signals.pick("break", signals.active(self.m))
            return color, left_of(focus.at - minutes * 60, focus.at, now)
        sleep = getattr(self.m, "sleep", None)
        if sleep is not None and getattr(sleep, "until", 0) > 0:
            return SLEEP, left_of(sleep.started, sleep.until, now)
        countdown = getattr(self.m, "countdown", None)
        left = countdown.closest() if countdown is not None else None     # (on its own clock: monotonic, see countdown.py)
        if left is not None:
            return COUNTDOWN, left
        return None

    def wanted(self) -> bool:
        """The watcher runs only while a timer runs (they say so through manager._changed when they
        start and end, which calls sync), the setting is on and there is a keyboard to show it on."""
        return self.enabled() and self.now_showing() is not None and bool(self.keyboards())

    # ---- what a frame gets ----------------------------------------------------------------

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The F-keys of this light while a timer runs, at this brightness (percent); None otherwise."""
        if not self.enabled():
            return None
        keys = self.leds(dev)
        if not keys:
            return None
        showing = self.now_showing()
        if showing is None:
            return None
        color, left = showing
        f = level / 100
        return {at: scale(c, f) for at, c in zip(keys, bar(left, False, len(keys), color))}

    # ---- the thread -----------------------------------------------------------------------

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the setting change."""
        if self._stop.is_set() or not self.wanted():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="timerkeys", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """The setting changed: show it, or let the keys go."""
        self.sync()
        self.poll(force=True)

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._guard:
                if not self.wanted():
                    self._thread = None
                    break
            try:
                self.poll()
            except Exception:
                log.exception("timer keys: a look failed")
            self._stop.wait(POLL)
        if self._shown is not None:
            self._shown = None
            self.reapply()

    def poll(self, force: bool = False) -> None:
        """Send plain-color keyboards their color again when the bar has visibly moved, or a timer
        began or ended. (Looks drawn every frame pick it up by themselves.)"""
        showing = self.now_showing()
        shown = None if showing is None else (showing[0], round(showing[1] * STEPS))
        if shown != self._shown or force:
            self._shown = shown
            self.reapply()

    def reapply(self) -> None:
        """Keyboards that show a plain color aren't redrawn by themselves: send them their color again.
        Not the ones Glowstage hasn't driven this session, or that run the keyboard's own lighting."""
        m = self.m
        with m.lock:
            for dev in self.keyboards():
                st = m.micmute.effective(dev.id, m.states.get(dev.id))      # (red, while this light shows the mute: micmute.py)
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and not st.pulses_plain and dev.id in m._applied:
                    worker.submit(st, instant=True)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        showing = self.now_showing()
        return {"on": self.enabled(), "keyboards": [{"id": d.id, "name": d.name} for d in self.keyboards()],
                "shown": showing is not None}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        boards = ", ".join(d.name for d in self.keyboards()) or "no keyboard it knows the F-keys of"
        return f"on ({boards})"
