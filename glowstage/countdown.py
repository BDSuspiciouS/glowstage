"""Countdown: a kitchen timer in light. Tea, a pizza in the oven, the laundry: start a countdown, and
when the time is up your lights pulse in warm orange, so you notice it from across the room (Home, the
tray, Ctrl+K, the phone remote and the link /do/countdown/<minutes>).

Up to 3 at once, each from 1 to 180 minutes, each with a label of your own if you like ("Tea",
"Pizza", up to 30 characters). The window offers 3, 5, 10, 15 and 30 minutes and a number field.

While it runs, nothing changes in your lights. When one ends it rings: the lights give three soft
orange pulses (the same pulse as `Glowstage.exe --flash` and /do/flash, attention.py), and again every
30 seconds until you press Done, or 10 minutes have passed: then it is over by itself. Stop on a
countdown that still runs simply drops it. Done ends the ones that ring.

The ringing is in "Why did my lights change?" as a pulse ("Countdown: Tea is done"), once, when it starts
to ring: not for the repeats every 30 seconds, and not for its end. Like every pulse it is no change you
can undo.

What the pulse does with the rest of Glowstage is what attention.notify does:
  - "Soften flashes" (Setup) makes the pulse slower and softer, as it does for every pulse;
  - a light that is off, offline or that you leave alone doesn't pulse, and while the light show runs
    it keeps the lights. When no light can show the pulse at that moment, the countdown goes on ringing
    (the window, the tray and the phone say so) and tries again at the next pulse, 30 seconds later;
  - quiet hours (quiet.py) do NOT hold it back. They are for what flashes by itself (a program, a
    sound alert, a script). A countdown is something you set yourself, and one that stays dark would
    be the one that lets the pizza burn: like "Find me" on the phone, it always shows.

Nothing is saved, like the focus timer: after a restart no countdown runs. Starting one doesn't touch
your lights, presets in turn, the focus timer or the sleep timer; they all go on beside it.

The clock is time.monotonic, so setting the clock of the PC (summer time, a sync) can't make a
countdown early or late. On Windows monotonic may or may not count the time the PC sleeps, which
depends on the Windows version. So the time asleep is looked at too: the thread looks every second, and
when the wall clock has moved on much more than monotonic did since the last look (the PC slept, which
is the only thing that does that to a thread that looks every second), the running countdowns are
brought forward by that difference. A countdown that ended while the PC slept rings when it wakes.
(Setting the wall clock forward by more than half a minute looks the same, and then rings early; setting
it back is never mistaken for anything.)

It has a thread only while a countdown exists, and the manager stops it when the app stops.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass

from .attention import telling

log = logging.getLogger(__name__)

MAX_COUNTDOWNS = 3                  # at once
MINUTES = (1, 180)                  # what you can ask for
CHOICES = (3, 5, 10, 15, 30)        # minutes, as offered
LABEL_MAX = 30                      # characters of a label
COLOR = "#ff8a1f"                   # the pulse: a warm orange (also what the F-keys show it in)
ROUNDS = 3                          # pulses in a row (attention.notify)
REPEAT = 30.0                       # seconds between two pulses of one that rings
RING_LIMIT = 600.0                  # seconds it rings at most (10 minutes), then it is over
POLL = 1.0                          # seconds between two looks at the clock
SLEEP_GAP = 30.0                    # seconds the wall clock may run ahead of monotonic before we take it for sleep


def clean_minutes(value) -> int:
    """A whole number of minutes from 1 to 180 (a number, or text that is one); ValueError otherwise."""
    if isinstance(value, bool):
        value = None
    elif isinstance(value, float):
        value = int(value) if value.is_integer() else None
    elif isinstance(value, str):
        text = value.strip()
        value = int(text) if text.isascii() and text.isdigit() and len(text) <= 6 else None
    elif not isinstance(value, int):
        value = None
    if value is None or not MINUTES[0] <= value <= MINUTES[1]:
        raise ValueError(f"Choose between {MINUTES[0]} and {MINUTES[1]} minutes")
    return value


def clean_label(value) -> str:
    """The label as it is kept: trimmed, one space between words; "" for none. ValueError when it isn't
    text, is longer than 30 characters or holds a character that doesn't print."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("A label is text")
    text = " ".join(value.split())
    if len(text) > LABEL_MAX:
        raise ValueError(f"A label can be up to {LABEL_MAX} characters")
    if not text.isprintable():
        raise ValueError("A label can only have letters, numbers and punctuation")
    return text


def clock_text(seconds: float) -> str:
    """4:32, or 1:05:00 from an hour on."""
    s = max(0, int(math.ceil(seconds)))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


@dataclass
class _Item:
    id: int
    label: str
    minutes: int
    start: float                    # monotonic, when it began
    end: float                      # ... when the time is up
    ringing_since: float | None = None
    next_pulse: float = 0.0

    @property
    def name(self) -> str:
        return self.label or f"{self.minutes} min"


class Countdown:
    def __init__(self, manager, clock=time.monotonic, wall=time.time):
        self.manager = manager
        self._clock = clock
        self._wall = wall
        self._items: list[_Item] = []
        self._serial = 0
        self._last: tuple[float, float] | None = None     # (monotonic, wall) at the last look: to see that the PC slept
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- what is there -----------------------------------------------------------------------

    @property
    def active(self) -> bool:
        """Some countdown exists (it runs or it rings)."""
        return bool(self._items)

    @property
    def ringing(self) -> bool:
        return any(it.ringing_since is not None for it in list(self._items))

    def signature(self) -> tuple:
        """What the tray menu depends on: which countdowns there are and which of them ring."""
        return tuple((it.id, it.ringing_since is not None) for it in list(self._items))

    def listed(self) -> list[tuple[int, str, bool, float]]:
        """(number, name, rings, when it ends on the wall clock) of each, for the tray's menu; one without a name of
        its own is "countdown of 20 min". No lock: the menu is built on the tray's thread, which never waits."""
        now, wall = self._clock(), self._wall()
        return [(it.id, it.label or f"countdown of {it.name}", it.ringing_since is not None, wall + it.end - now)
                for it in list(self._items)]

    def describe(self, now: float | None = None, wall: float | None = None) -> dict | None:
        """For the window, the phone and the tray: None when there is no countdown. `at` is when it ends
        on the wall clock (an estimate: the window counts down from it), `left` the seconds to go."""
        with self._lock:
            if not self._items:
                return None
            now = self._clock() if now is None else now
            wall = self._wall() if wall is None else wall
            items = []
            for it in self._items:
                ringing = it.ringing_since is not None
                left = 0 if ringing else max(0, math.ceil(it.end - now))
                name = it.name
                items.append({"id": it.id, "label": it.label, "name": name, "minutes": it.minutes,
                              "state": "ringing" if ringing else "running", "left": left,
                              "at": wall + (0 if ringing else it.end - now), "clock": clock_text(left),
                              "text": f"{name} is done" if ringing else f"{name}: {clock_text(left)} left"})
            return {"items": items, "ringing": any(i["state"] == "ringing" for i in items), "count": len(items),
                    "max": MAX_COUNTDOWNS, "choices": list(CHOICES), "color": COLOR}

    def closest(self, now: float | None = None) -> float | None:
        """For the F-keys (timerkeys.py): how much is left, 0 to 1, of the running countdown that ends first;
        None when none runs (one that rings is over as far as the bar goes)."""
        with self._lock:
            now = self._clock() if now is None else now
            running = [it for it in self._items if it.ringing_since is None]
            if not running:
                return None
            it = min(running, key=lambda i: i.end)
            span = it.end - it.start
            return 0.0 if span <= 0 else max(0.0, min(1.0, (it.end - now) / span))

    # ---- start and stop ----------------------------------------------------------------------

    def start(self, minutes, label="", now: float | None = None) -> int:
        """A new countdown; its number. ValueError for a bad number of minutes or label, or when 3 already
        exist. Nothing in the lights changes."""
        minutes, label = clean_minutes(minutes), clean_label(label)
        with self._lock:
            if self._stop.is_set():
                raise ValueError("Glowstage is closing")
            if len(self._items) >= MAX_COUNTDOWNS:
                raise ValueError(f"{MAX_COUNTDOWNS} countdowns are running already: stop one first")
            now = self._clock() if now is None else now
            if not self._items:
                self._last = (now, self._wall())
            self._serial += 1
            self._items.append(_Item(self._serial, label, minutes, now, now + minutes * 60))
            log.info("Countdown: %d min%s", minutes, f" ({label})" if label else "")
            number = self._serial
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="countdown", daemon=True)
                self._thread.start()
        self._wake.set()
        self.manager._changed()
        return number

    def cancel(self, number: int | None = None) -> bool:
        """Stop one countdown (it runs or it rings), or all of them. Whether there was something to stop."""
        with self._lock:
            keep = [it for it in self._items if number is not None and it.id != number]
            gone = len(self._items) - len(keep)
            self._items = keep
        if gone:
            log.info("Countdown: %d stopped", gone)
            self.manager._changed()
        return bool(gone)

    def done(self, number: int | None = None) -> int:
        """Done: end the countdowns that ring (one, or all of them). How many. The pulse that is going on
        finishes (a few seconds); no new one comes."""
        with self._lock:
            keep = [it for it in self._items if it.ringing_since is None or (number is not None and it.id != number)]
            gone = len(self._items) - len(keep)
            self._items = keep
        if gone:
            log.info("Countdown: done, %d ended", gone)
            self.manager._changed()
        return gone

    def stop(self) -> None:
        """The app stops: the thread ends and no new countdown starts."""
        self._stop.set()
        self._wake.set()

    # ---- the clock ---------------------------------------------------------------------------

    def tick(self, now: float | None = None, wall: float | None = None) -> bool:
        """One look: bring the countdowns forward by the time the PC slept, start ringing the ones whose time is
        up, pulse for the ones that ring, end the ones that rang long enough. False once none is left."""
        pulse, changed, rang = False, False, []
        with self._lock:
            if not self._items:
                return False
            now = self._clock() if now is None else now
            wall = self._wall() if wall is None else wall
            self._catch_up(now, wall)
            for it in list(self._items):
                if it.ringing_since is None and now >= it.end:
                    it.ringing_since, it.next_pulse, changed = now, now, True
                    rang.append(it.label or f"{it.minutes} min")
                    log.info("Countdown: %s is done", rang[-1])
                if it.ringing_since is None:
                    continue
                if now - it.ringing_since >= RING_LIMIT:
                    self._items.remove(it)
                    changed = True
                    log.info("Countdown: %s rang for 10 minutes: over", it.label or f"{it.minutes} min")
                elif now >= it.next_pulse:
                    it.next_pulse = now + REPEAT
                    pulse = True
            left = bool(self._items)
        if pulse:
            # (only the first pulse of a ring is told to "Why did my lights change?": the repeats every 30 seconds are the same event)
            self._pulse(f"Countdown: {' and '.join(rang)} {'is' if len(rang) == 1 else 'are'} done" if rang else "")
        if changed:
            self.manager._changed()
        return left

    def _catch_up(self, now: float, wall: float) -> None:
        """The wall clock ran ahead of monotonic since the last look by more than SLEEP_GAP seconds: the PC slept
        and monotonic didn't count it. The running countdowns lose that time."""
        last, self._last = self._last, (now, wall)
        if last is None:
            return
        gap = (wall - last[1]) - (now - last[0])
        if gap > SLEEP_GAP:
            log.info("Countdown: the PC was asleep for about %d seconds", gap)
            for it in self._items:
                if it.ringing_since is None:
                    it.start -= gap         # (both move: the F-keys bar is the part left of the same whole)
                    it.end -= gap

    def _pulse(self, why: str = "") -> None:
        """The pulse. Never raises: a light that can't show it now is tried again at the next one. why: what the
        list "Why did my lights change?" says about it (the first pulse of a ring only; "" tells nothing)."""
        try:
            with telling(why, "Countdown"):
                self.manager.attention.notify(COLOR, None, ROUNDS)
        except ValueError as e:
            log.info("Countdown: no light could show the pulse now: %s", e)
        except Exception:
            log.exception("Countdown: the pulse failed")

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(POLL)
            self._wake.clear()
            if self._stop.is_set():
                break
            with self._lock:
                if not self._items:
                    self._thread = None     # (decided under the lock start() takes: a countdown added now isn't lost)
                    return
            try:
                self.tick()
            except Exception:
                log.exception("Countdown: a step failed")
        with self._lock:
            self._thread = None
