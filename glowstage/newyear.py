"""Count down to the new year (Setup → Schedule; off until you switch it on). On New Year's Eve, from
23:59:50 by the PC's own clock, your lights count down the last ten seconds: a sweep of warm light that
shrinks along every light, one tenth a second (the "countdown" look, effects.py), nothing that flashes.
At midnight they burst into the Fireworks look for ten minutes, and then they go back to how they were.
"Try it now" runs the same countdown and 30 seconds of fireworks right away, so you can see it.

Same shape as the breathing exercise (breathe.py): the lights run a look that the effect engine draws
every frame (so it is smooth on fast lights), and this class only says when the countdown began and
how many seconds were left (snapshot(), passed on in the frame's ctx). Nothing is sent from a thread.
It is a "this session" thing: nothing of the takeover is saved, so if Glowstage or Windows stops
meanwhile the lights come back as they were. Only the switch is kept (the setting "newyear_countdown").

It never fights you. A light you (or anything else) change meanwhile stops and keeps what you made of
it; when no light is left, it is over. Undo is such a change too. Locked lights ("leave this light
alone") are passed by, lights that are off aren't switched on. Someone's home mode and an automatic
look (a game, a call, a video) are left alone: at midnight nothing starts while they run. The sleep
timer, a wake-up, presets in turn, a focus timer, a breathing exercise and following the wallpaper
starting end it (you can't have two things decide the look of the lights). While you're away
(away.py) the lights are left alone and the end waits until you are back.

The clock. It starts only from 23:59:50 up to midnight on 31 December, and only once a year. It is
the PC's local clock, read as a plain date and time: the day changing at midnight is the point of
it, and the ten seconds before it never hold a clock change. A PC that was asleep: if the countdown was
running and the PC wakes more than GRACE seconds after midnight, the lights are given back and no
fireworks start late; one that wakes after 23:59:50 on its own starts nothing at all after midnight.
The ten minutes of fireworks are measured on the same clock; if it jumps meanwhile (a PC that slept, a
clock set by hand) they end and the lights are given back.
"""

from __future__ import annotations

import datetime
import logging
import threading
import time

log = logging.getLogger(__name__)

SETTING = "newyear_countdown"      # the switch, in the settings
EFFECT_COUNT = "countdown"         # the looks' ids in effects.py
EFFECT_SHOW = "fireworks"
COUNT = 10                         # seconds of countdown
SHOW = 600                         # seconds of fireworks at midnight (10 minutes)
TRY_SHOW = 30                      # ... and for "Try it now"
GRACE = 5.0                        # seconds after midnight the countdown may still turn into fireworks
SHOW_SPEED = 60                    # how often the rockets go up
POLL = 0.25                        # seconds between two looks at the clock and the lights while it runs
IDLE_POLL = 0.5                    # ... and while it waits for New Year's Eve


def seconds_left(now: datetime.datetime) -> float | None:
    """The seconds from `now` to the new year, on 31 December; None on any other day."""
    if (now.month, now.day) != (12, 31):
        return None
    return (datetime.datetime(now.year + 1, 1, 1) - now).total_seconds()


def next_eve(now: datetime.datetime) -> datetime.date:
    """The 31 December the countdown waits for: today's if it hasn't started yet, else next year's."""
    left = seconds_left(now)
    year = now.year + 1 if left is not None and left <= COUNT else now.year
    return datetime.date(year, 12, 31)


class NewYearCountdown:
    def __init__(self, manager, clock=None):
        self.manager = manager
        self.clock = clock or datetime.datetime.now     # (the tests hand in their own)
        self.phase = ""                     # "count" or "show"; empty when it doesn't run
        self.trial = False                  # started by "Try it now"
        self._target: datetime.datetime | None = None   # the moment the new year begins
        self._show_at: datetime.datetime | None = None  # when the fireworks began
        self._show_len = 0
        self._timing: tuple[float, float] | None = None  # (time.monotonic() at the start, seconds left then): what the engine reads
        self._lights: dict[str, tuple[dict, int]] = {}   # id -> (the light's look before, its change count after our change)
        self._preset = ""                   # the preset that was showing before
        self._count = 0                     # how many lights took part
        self._ran = 0                       # the year whose countdown started (or was left out): it runs once
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return bool(self.phase)

    @property
    def enabled(self) -> bool:
        return bool(self.manager.config["settings"].get(SETTING))

    # ---- what the engine and the windows ask ------------------------------------------------------

    def snapshot(self, now: float) -> dict | None:
        """For the effect engine (ctx["newyear"]): the seconds left to the new year (negative: past it)."""
        run = self._timing
        if run is None:
            return None
        began, left = run
        return {"left": left - (now - began)}

    def describe(self, now: datetime.datetime | None = None) -> dict:
        """For Setup (and the phone): the switch, what runs now and what comes next."""
        now = self.clock() if now is None else now
        with self._lock:
            if self.phase == "count":
                text = "Counting down to the new year."
            elif self.phase == "show":
                text = "Fireworks, for a trial." if self.trial else "Happy new year: fireworks until the lights go back."
            elif self.enabled:
                eve = next_eve(now)
                text = f"Starts at 23:59:50 on {eve.day} December {eve.year}."
            else:
                text = ""
            return {"on": self.enabled, "phase": self.phase, "trial": self.trial, "text": text}

    # ---- start and stop ---------------------------------------------------------------------------

    def start(self) -> None:
        """Watch the clock (from Glowstage's start, and when the switch goes on)."""
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="new-year", daemon=True)
            self._thread.start()
        self._wake.set()

    def set_enabled(self, on: bool) -> None:
        """The switch changed: on starts watching, off ends a countdown that runs."""
        if on:
            self.start()
        else:
            self.cancel()

    def try_now(self, now: datetime.datetime | None = None) -> None:
        """The same countdown and 30 seconds of fireworks, right now."""
        now = self.clock() if now is None else now
        if self.manager.automations.active:
            raise ValueError("A game, call or video look is on right now: try it when it's over")
        if not self._begin(now, now + datetime.timedelta(seconds=COUNT), TRY_SHOW, trial=True):
            raise ValueError("Switch some lights on first")
        self.start()

    def cancel(self) -> None:
        """Stop: the lights go back to how they were (a light you changed meanwhile stays as you set it)."""
        with self._lock:
            if not self.active:
                return
            self._release()
            self._put_back()
            self._end("stopped")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def release(self, ids) -> dict[str, dict]:
        """Stop on these lights (something else takes them over, like away.py): the look they had before."""
        with self._lock:
            own = {i: self._lights.pop(i)[0] for i in list(ids) if i in self._lights}
            if own and not self._lights:
                self._end("the lights were switched off while you were away")
            return own

    # ---- the steps --------------------------------------------------------------------------------

    def _pick(self) -> list[str]:
        """The lights that take part: the ones that are on and answering (never a light you leave alone)."""
        m = self.manager
        with m.lock:
            return [i for i in m.targets() if i in m.states and m.states[i].on and m.devices[i].online]

    def _begin(self, now: datetime.datetime, target: datetime.datetime, show_len: int, trial: bool) -> bool:
        """The countdown to `target` on the lights that are on. False when there are none."""
        m = self.manager
        if not self._pick():
            return False
        m.cycle.cancel()                # these don't all decide what the lights look like
        m.wallpaper.cancel()
        m.focus.cancel()
        m.sleep.cancel()
        m.wake.cancel()
        m.breathe.cancel()
        with self._lock:
            if self.active:             # a new start begins again (from the lights as they were)
                self.cancel()
            ids = self._pick()
            if not ids:
                return False
            with m.lock:
                before = {i: m.states[i].to_dict() for i in ids}
            self._preset = m.config["settings"].get("active_preset", "")
            self._count = len(ids)
            self.phase, self.trial, self._target, self._show_len, self._show_at = "count", trial, target, show_len, None
            self._timing = (time.monotonic(), (target - now).total_seconds())     # (before the lights get the look: the first frame knows its time)
            log.info("New year: %d lights count down%s", len(ids), " (a trial)" if trial else "")
            # (not saved: if Glowstage stops meanwhile, the lights come back as they were)
            with m.cause("New year countdown"), m.saying("New year countdown"):
                m._apply({i: {"on": True, "mode": "effect", "effect": EFFECT_COUNT, "pulse": 0} for i in ids},
                         preset="", save=False)
            self._lights = {i: (before[i], m.touches(i)) for i in ids}
        m._changed()
        return True

    def _fire(self, now: datetime.datetime) -> None:
        """Midnight: the lights burst into fireworks."""
        m = self.manager
        self.phase, self._show_at, self._timing = "show", now, None
        log.info("New year: fireworks for %d s", self._show_len)
        with m.cause("New year countdown"), m.saying("New year fireworks"):
            m._apply({i: {"mode": "effect", "effect": EFFECT_SHOW, "speed": SHOW_SPEED, "pulse": 0} for i in self._lights},
                     preset="", save=False)
        self._lights = {i: (look, m.touches(i)) for i, (look, _) in self._lights.items()}
        m._changed()

    def _release(self) -> None:
        """A light changed by anything else since our change is yours again. If it still carries our
        look (you only changed its brightness or switched it off), it gets its old look with what you
        did kept."""
        m = self.manager
        with m.lock:
            gone = [i for i, (_, n) in self._lights.items() if i not in m.states or m.touches(i) != n]
            repairs = {}
            for i in gone:
                st = m.states.get(i)
                if st is not None and st.mode == "effect" and st.effect in (EFFECT_COUNT, EFFECT_SHOW):
                    repairs[i] = {**self._lights[i][0], "on": st.on, "brightness": st.brightness}
            for i in gone:
                del self._lights[i]
        if repairs:
            with m.cause("New year countdown"):
                m._apply(repairs, preset=m.config["settings"].get("active_preset", ""))

    def _put_back(self) -> None:
        """The lights that are still ours, as they were before."""
        m = self.manager
        looks = {i: look for i, (look, _) in self._lights.items() if i in m.states}
        if looks:
            # (the preset that was showing is only showing again when every light is back to it)
            same = len(looks) == self._count
            with m.cause("New year countdown"):
                m.restore_looks(looks, self._preset if same else m.config["settings"].get("active_preset", ""), own=set(looks))
        self._lights = {}

    def _maybe_start(self, now: datetime.datetime) -> None:
        """23:59:50 on 31 December: begin, once a year. Nothing starts at any other time (a PC that wakes at
        00:05 finds the countdown long over)."""
        left = seconds_left(now)
        if left is None or not 0 < left <= COUNT or self._ran == now.year:
            return
        m = self.manager
        if m.presence.active or m.automations.active:
            log.info("New year: left alone, %s is on", "Someone's home mode" if m.presence.active else "an automatic look")
            self._ran = now.year
            return
        if self._begin(now, datetime.datetime(now.year + 1, 1, 1), SHOW, trial=False):
            self._ran = now.year

    def tick(self, now: datetime.datetime | None = None) -> bool:
        """One look at the clock and the lights. False once there is nothing to watch for."""
        now = self.clock() if now is None else now
        m = self.manager
        with self._lock:
            if not self.active:
                if self.enabled:
                    self._maybe_start(now)
                return self.enabled or self.active
            if not self.enabled and not self.trial:     # (switched off meanwhile)
                self.cancel()
                return False
            if m.away.holding:
                return True                     # (the lights are left alone while you're away; the end waits for you)
            self._release()
            if not self._lights:
                self._end("every light was changed by hand")
                return self.enabled
            if self.phase == "count":
                left = (self._target - now).total_seconds()
                if left > COUNT + 1:            # (the clock was set back)
                    self._put_back()
                    self._end("the clock changed")
                elif left <= 0:
                    if -left > GRACE:           # (the PC was asleep at midnight: nothing happens late)
                        self._put_back()
                        self._end("past midnight")
                    else:
                        self._fire(now)
            else:
                elapsed = (now - self._show_at).total_seconds()
                if not 0 <= elapsed < self._show_len:
                    self._put_back()
                    self._end("the fireworks are over" if elapsed >= 0 else "the clock changed")
            return self.enabled or self.active

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(POLL if self.active else IDLE_POLL)
            self._wake.clear()
            try:
                if not self.tick():
                    return
            except Exception:
                log.exception("New year: a step failed")

    def _end(self, why: str) -> None:
        log.info("New year over: %s", why)
        self.phase, self.trial = "", False
        self._target = self._show_at = self._timing = None
        self._show_len = self._count = 0
        self._lights = {}
        self.manager._changed()
