"""OK to wake (Setup → Schedule; off until you switch it on): the bedside lamp of a child who can't tell the
time yet. One light you pick shows a dim, soft amber from a bedtime you set ("stay in bed") and turns a
calm green at the wake time ("you can get up"). The green stays for a while (15, 30 or 60 minutes) and
then the lamp goes back to how it was before bedtime, on or off. Nothing flashes: the change from amber
to green is a fade of a few seconds, and the amber is as dim as you set it (a low brightness).

"Color-blind friendly signals" (Setup → App, signals.py): a child who can't tell the amber from the
green can't tell "stay in bed" from "you can get up". With the setting on the lamp is amber from
bedtime and a calm sky blue at the wake time instead of green: blue and amber are told apart by
nearly everyone. A LED's blue is very strong, so the blue is dimmer than the green (BLUE_BRIGHT, 20 %
against GREEN_BRIGHT, 30 %). The window and the phone say "blue" where they said "green". The setting is
read at every look (a few seconds), so switching it in the night changes the lamp at once, no restart.

What it does with the rest of Glowstage:
  - While it holds the lamp it is left alone by everything that isn't you at that lamp: presets, All
    off, schedules, the light show, automatic looks, timers, pulses (a program, a countdown, /do/flash),
    Undo and the wake-up sunrise skip it
    (manager.held_ids(), the same rule as "leave this light alone"). Switching the lamp itself, or
    changing it from its own card or the phone, takes it back for the night: it is yours then, the
    amber doesn't return until the next night, and nothing is put back.
  - A light you leave alone (locked) works too: you picked it here on purpose, like naming it by hand.
  - The night limit still applies: amber is far below it, and the green is a calm 30 % that the limit
    keeps to like any other light. Quiet hours are about flashes and don't apply: nothing flashes here.
  - It never touches Undo (nothing is remembered for it) and is logged as "OK to wake".
  - The PC being locked or you being away doesn't matter: the lamp isn't the PC's.

Nothing is saved but the setting. The amber and the green are shown like the wake-up sunrise does
(wake.py): not saved, so the lamp's saved look is still the one from before bedtime. That is also what
it goes back to, and it is how a restart in the middle of the night works: Glowstage starts, reads the
clock, sees it is between bedtime and wake time (or in the green) and shows it again.

The clock. Like schedules and the night limit it is the PC's local clock as plain times and weekdays
(night.py's TIME, schedules' weekday numbers 0 = Monday): what to show is worked out from the clock at
every look, never counted from a start. So a PC that sleeps or hibernates shows the right thing when
it wakes up, and a clock change (daylight saving) just moves the night by an hour of the clock: bedtime and
wake time stay the times on the wall. The days are the mornings it works: "Weekdays" means amber on
Sunday to Thursday evening and green on Monday to Friday morning.
"""

from __future__ import annotations

import datetime
import logging
import threading
import time
from typing import NamedTuple

from . import signals
from .colors import hex_to_rgb, kelvin_to_rgb, lerp, rgb_to_hex
from .night import TIME
from .state import LightState

log = logging.getLogger(__name__)

SETTING = "ok_to_wake"
DEFAULT = {"on": False, "light": "", "bed": "19:30", "wake": "07:00", "days": [0, 1, 2, 3, 4, 5, 6], "dim": 8, "minutes": 30}
DIM_CHOICES = (2, 3, 5, 8, 10, 15, 20)       # percent, as offered for the amber
MINUTES_CHOICES = (15, 30, 60)               # how long the green stays
AMBER = rgb_to_hex(kelvin_to_rgb(1800))      # a deep, warm amber
GREEN = signals.pick("go", False)            # a calm green
GREEN_BRIGHT = 30                            # percent
BLUE = signals.pick("go", True)              # "Color-blind friendly signals": a calm sky blue instead of the green ...
BLUE_BRIGHT = 20                             # ... and dimmer, a LED's blue is very strong (percent)
FADE = 4.0                                   # seconds the amber takes to become green
TRY_AMBER = 5.0                              # "Try it": seconds of amber ...
TRY_GREEN = 5.0                              # ... and then of green (after the fade)
POLL = 4.0                                   # seconds between two looks at the clock and the lamp
FAST = 0.5                                   # ... and while it fades
LONGEST_NIGHT = 16 * 60                      # minutes from bedtime to wake time, at most
SHORTEST_NIGHT = 10


def _minutes(text: str) -> int:
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def night_length(bed: str, wake: str) -> int:
    """The minutes from bedtime to wake time (over midnight when the wake time is earlier)."""
    return (_minutes(wake) - _minutes(bed)) % 1440


def _days(raw) -> list[int] | None:
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    if not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in raw):
        return None
    return sorted(set(raw))


def _fits(bed: str, wake: str, minutes: int) -> bool:
    """Bedtime and wake time make a night that can be shown: not too short or long, and the green
    is over before the next bedtime."""
    length = night_length(bed, wake)
    return SHORTEST_NIGHT <= length <= LONGEST_NIGHT and 1440 - length >= minutes


def clean(raw) -> dict:
    """The setting as saved. The file can be edited by hand: anything that isn't right is the default."""
    s = {**DEFAULT, **raw} if isinstance(raw, dict) else dict(DEFAULT)
    for key in ("bed", "wake"):
        if not (isinstance(s[key], str) and TIME.fullmatch(s[key])):
            s[key] = DEFAULT[key]
    for key, choices in (("dim", DIM_CHOICES), ("minutes", MINUTES_CHOICES)):
        v = s[key]
        s[key] = v if isinstance(v, int) and not isinstance(v, bool) and v in choices else DEFAULT[key]
    if not _fits(s["bed"], s["wake"], s["minutes"]):
        s["bed"], s["wake"] = DEFAULT["bed"], DEFAULT["wake"]
    s["days"] = _days(s["days"]) or list(DEFAULT["days"])
    s["light"] = s["light"] if isinstance(s["light"], str) and len(s["light"]) <= 200 else ""
    s["on"] = s["on"] is True
    return {key: s[key] for key in DEFAULT}


class Window(NamedTuple):
    phase: str                  # "amber" or "green"
    wake: datetime.datetime     # the wake time this night ends in: names the night
    start: datetime.datetime
    end: datetime.datetime


def window(s: dict, now: datetime.datetime) -> Window | None:
    """What the clock says at `now` (naive local time): amber, green or nothing. Worked out from the
    clock alone, so a PC that slept or a clock that changed needs no care."""
    length = night_length(s["bed"], s["wake"])
    for back in (-1, 0, 1):             # the night that holds `now` ends in the morning of yesterday, today or tomorrow
        day = (now + datetime.timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)
        if day.weekday() not in s["days"]:
            continue
        wake = day + datetime.timedelta(minutes=_minutes(s["wake"]))
        bed = wake - datetime.timedelta(minutes=length)
        if bed <= now < wake:
            return Window("amber", wake, bed, wake)
        end = wake + datetime.timedelta(minutes=s["minutes"])
        if wake <= now < end:
            return Window("green", wake, wake, end)
    return None


def next_bedtime(s: dict, now: datetime.datetime) -> datetime.datetime | None:
    """The next bedtime after `now` (None when the days leave none, which they never do)."""
    length = night_length(s["bed"], s["wake"])
    for ahead in range(0, 9):
        day = (now + datetime.timedelta(days=ahead)).replace(hour=0, minute=0, second=0, microsecond=0)
        if day.weekday() not in s["days"]:
            continue
        bed = day + datetime.timedelta(minutes=_minutes(s["wake"]) - length)
        if bed > now:
            return bed
    return None


def look(phase: str, dim: int, seconds: float = 0.0, blind: bool = False) -> tuple[str, int]:
    """The color and brightness of the lamp: amber at `dim` %, or `seconds` into the green (the first
    FADE seconds are the fade from the amber). With `blind` ("Color-blind friendly signals") the
    green is the calm blue, and dimmer."""
    if phase == "amber":
        return AMBER, dim
    p = max(0.0, min(1.0, seconds / FADE))
    go, bright = (BLUE, BLUE_BRIGHT) if blind else (GREEN, GREEN_BRIGHT)
    return rgb_to_hex(lerp(hex_to_rgb(AMBER), go, p)), round(dim + (bright - dim) * p)


class OkToWake:
    def __init__(self, manager, clock=None):
        self.manager = manager
        self.clock = clock or datetime.datetime.now      # () -> naive local datetime (the tests hand in their own)
        self.phase = ""                     # "amber" or "green" while the lamp is held; empty when it isn't
        self.trial = False                  # "Try it" is showing
        self._light = ""
        self._night: datetime.datetime | None = None    # the wake time of the night that is held
        self._done: datetime.datetime | None = None     # the night you took the lamp back: not again
        self._before: dict | None = None                # the lamp as it was before bedtime
        self._touch = 0                                 # its change count after our last step
        self._trial_at = 0.0                            # time.monotonic() when "Try it" started
        self._delay = POLL
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the setting ---------------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return clean(self.manager.config["settings"].get(SETTING))

    def configure(self, on, light, bed, wake, days, dim, minutes) -> None:
        """Save the setting (checked first) and use it right away."""
        light = light if isinstance(light, str) else ""
        bed, wake = str(bed or ""), str(wake or "")
        if not TIME.fullmatch(bed) or not TIME.fullmatch(wake):
            raise ValueError("Times look like 19:30")
        if bed == wake:
            raise ValueError("Bedtime and wake time have to be different times")
        days = _days(days)
        if days is None:
            raise ValueError("Choose at least one day")
        for value, choices in ((dim, DIM_CHOICES), (minutes, MINUTES_CHOICES)):
            if not (isinstance(value, int) and not isinstance(value, bool) and value in choices):
                raise ValueError("Choose one of the levels offered")
        if not _fits(bed, wake, minutes):
            raise ValueError("Bedtime and wake time must be 10 minutes to 16 hours apart, and the green must be over before the next bedtime")
        if light and light not in self.manager.devices:
            raise ValueError("That light isn't there any more")
        on = bool(on)
        if on and not light:
            raise ValueError("Choose the light first")
        self.manager.config["settings"][SETTING] = {"on": on, "light": light, "bed": bed,
                                                    "wake": wake, "days": days, "dim": dim, "minutes": minutes}
        self.manager.config.save_soon()
        self.start()
        self.tick()
        self.manager._changed()

    # ---- what the window and the other parts ask -----------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self.phase)

    def held_ids(self) -> set[str]:
        """The light that is held now (nothing but you at that light changes it). No lock: the manager asks this while it
        holds its own."""
        light = self._light
        return {light} if self.phase and light else set()

    def describe(self, now: datetime.datetime | None = None) -> dict:
        now = self.clock() if now is None else now
        s = self.settings
        go = "blue" if signals.active(self.manager) else "green"
        if self.trial:
            text = f"Showing amber, then {go}: this is what the lamp does."
        elif self.phase == "amber":
            text = f"Stay in bed: the lamp is amber until {s['wake']}."
        elif self.phase == "green":
            text = f"You can get up: the lamp is {go}."
        elif not s["on"]:
            text = ""
        elif s["light"] not in self.manager.devices:
            text = "The light you picked isn't there."
        else:
            at = next_bedtime(s, now)
            if at is None:
                text = ""
            else:
                days = (at.date() - now.date()).days
                when = "tonight" if days == 0 else "tomorrow" if days == 1 else f"on {at:%A}"
                text = f"Starts at {at:%H:%M} {when}."
        return {**s, "phase": self.phase, "trial": self.trial, "text": text,
                "dimChoices": list(DIM_CHOICES), "minutesChoices": list(MINUTES_CHOICES)}

    # ---- the steps ---------------------------------------------------------------------------------

    def start(self) -> None:
        """Watch the clock (from Glowstage's start, and when the setting is saved)."""
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="ok-to-wake", daemon=True)
            self._thread.start()
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("OK to wake: a step failed")
            self._wake.wait(self._delay)
            self._wake.clear()

    def try_now(self) -> None:
        """Amber for 5 seconds, then green for 5, on the light you picked, and then the lamp is as it was."""
        with self._lock:
            s = self.settings
            if self.phase and not self.trial:
                raise ValueError("The lamp is showing it for real right now")
            if not s["light"] or s["light"] not in self.manager.devices or s["light"] not in self.manager.states:
                raise ValueError("Choose the light first")
            if self.trial:
                self._put_back("tried again")
            self._begin(s["light"], "amber", None)
            self.trial = True
            self._trial_at = time.monotonic()
            self._show(0.0)
        self.start()
        self.manager._changed()

    def cancel(self) -> None:
        """Stop what shows (a trial, or tonight's amber): the lamp goes back to how it was, and it stays so tonight."""
        with self._lock:
            if self.active:
                if self._night is not None:
                    self._done = self._night
                self._put_back("stopped")

    def tick(self, now: datetime.datetime | None = None) -> None:
        """One look at the clock and the lamp: begin, step, or end what shows."""
        now = self.clock() if now is None else now
        m = self.manager
        with self._lock:
            self._delay = POLL
            s = self.settings
            win = window(s, now) if s["on"] and s["light"] else None
            if self.active:
                if self._light not in m.states:
                    self._end("the light is gone")
                    return
                if m.touches(self._light) != self._touch:      # (changed by you, or by anything else that could: it is yours)
                    if self._night is not None:
                        self._done = self._night
                    self._end("the lamp was changed by hand")
                    return
                if self.trial:
                    self._trial_step()
                    return
                if win is None or win.wake != self._night or s["light"] != self._light:
                    self._put_back("over")
                    # (a night that follows at once, or another light, begins below)
                else:
                    self.phase = win.phase
                    self._show((now - win.start).total_seconds() if win.phase == "green" else 0.0, win, now)
                    return
            if win is not None and win.wake != self._done and s["light"] in m.states:
                self._begin(s["light"], win.phase, win.wake)
                self._show((now - win.start).total_seconds() if win.phase == "green" else 0.0, win, now)

    def _trial_step(self) -> None:
        """Amber, then the fade to green and the green, on a clock of its own (it takes seconds, the wall clock is no use)."""
        ran = time.monotonic() - self._trial_at
        if ran >= TRY_AMBER + FADE + TRY_GREEN:
            self._put_back("tried")
            return
        self.phase = "amber" if ran < TRY_AMBER else "green"
        self._show(max(0.0, ran - TRY_AMBER))
        self._delay = FAST if TRY_AMBER - 0.6 <= ran < TRY_AMBER + FADE else 1.0

    def _begin(self, light: str, phase: str, night: datetime.datetime | None) -> None:
        """Take the lamp: what it looks like before is its saved look (what a restart shows too), or what it
        shows now when it has none saved."""
        m = self.manager
        with m.lock:
            saved = m.config["states"].get(light)
            self._before = (LightState.from_dict(saved) if isinstance(saved, dict) else m.states[light]).to_dict()
            self._touch = m.touches(light)
        self._light, self._night, self.phase = light, night, phase
        log.info("OK to wake: the lamp %s%s", phase, " (a trial)" if night is None else "")

    def _show(self, seconds: float, win: Window | None = None, now: datetime.datetime | None = None) -> None:
        """The lamp as it should look now (nothing is saved)."""
        m = self.manager
        color, bright = look(self.phase, self.settings["dim"], seconds, signals.active(m))
        step = {"on": True, "mode": "color", "color": color, "brightness": bright, "pulse": 0}
        if self.phase == "green" and seconds < FADE:
            self._delay = FAST
        elif win is not None and now is not None:
            self._delay = max(0.05, min(POLL, (win.end - now).total_seconds()))      # (the change comes at the wake time itself)
        words = "You can get up" if self.phase == "green" else "Stay in bed"
        with m.lock:
            st = m.states.get(self._light)
            if st is None or {k: getattr(st, k) for k in step} == step:
                return
        with m.cause("OK to wake", ramp=True), m.saying(words):
            # (by hand: you picked this lamp here, so even a light you leave alone shows it)
            m._apply({self._light: step}, preset=m.config["settings"].get("active_preset", ""), save=False, by_hand=True)
        self._touch = m.touches(self._light)

    def _put_back(self, why: str) -> None:
        """The lamp as it was before bedtime, and the hold ends."""
        m = self.manager
        light, before = self._light, self._before
        if before is not None and light in m.states:
            with m.cause("OK to wake"), m.saying("Back to how it was"):
                m._apply({light: before}, preset=m.config["settings"].get("active_preset", ""), save=False, by_hand=True)
        self._end(why)

    def _end(self, why: str) -> None:
        log.info("OK to wake over: %s", why)
        self.phase, self.trial = "", False
        self._light, self._night, self._before = "", None, None
        self._delay = POLL
        self.manager._changed()
