"""Breathe with your lights: a short guided breathing exercise in light, for a calm minute between two
games or before sleep (Home, the tray, Ctrl+K, a hotkey and the phone). Your lights slowly brighten as
you breathe in, stay while you hold and dim as you breathe out; afterwards they go back as they were.

Same shape as the focus timer (focus.py), with one difference in how it is drawn: the lights run a
look of their own ("breathe", effects.py) that the effect engine renders every frame, so it is smooth
on fast lights, and the timer only says when it began and which pattern it is (snapshot(), passed on
in the frame's ctx). Nothing is sent from a thread.

The pure part is at the top: the patterns, the curve (the brightness as a function of time, between
FLOOR and the light's own brightness: the look never goes above it), how many breaths fit in the time
you chose and when it ends. The last breath ends on an out-breath. So that nothing jumps, the lights
first settle down to the lowest point (LEAD) and, after the last out-breath, rise again for a moment
(TAIL) before they are given back.

It is a "this session" thing: nothing of it is saved, so after a restart it is off (the look isn't saved
either: the lights come back as they were). Only the last choice (pattern, length, color, lights) is
kept in the settings, as the default for next time.

It never fights you. A light you change by hand (a color, a look, a preset, its brightness or its
switch) stops breathing on that light and keeps what you made of it; when no light is left, the exercise
is over. An automatic look or Undo that changes a light does the same. Locked lights ("leave this light
alone") are passed by. Lights that are off aren't switched on. The sleep timer, a wake-up, presets in
turn, following the wallpaper, someone's home mode or a focus timer starting ends it (and it ends
those the same way: you can't have two things decide the look of the lights). While you are away
(away.py) the lights are left alone and the end waits until you are back; the lights away.py switches
off come back as they were.

Stop gives the lights back as they were right away.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import NamedTuple

log = logging.getLogger(__name__)

EFFECT = "breathe"                # the look's id in effects.py
FLOOR = 0.10                      # the lowest point of a breath, as a part of the light's own brightness
LEAD = 3.0                        # seconds the lights take to settle down to it before the first breath
TAIL = 3.0                        # seconds they take to come back up after the last out-breath
POLL = 0.5                        # seconds between two looks at the clock and the lights
DONE_SHOW = 8.0                   # seconds Home says "Done" after it ended by itself
LENGTHS = (1, 3, 5, 10)           # minutes, as offered
DEFAULT_PATTERN, DEFAULT_MINUTES, DEFAULT_COLOR = "calm", 3, "teal"

# The calm colors to pick from: id -> (name, color). Soft, never white or red.
COLORS = {
    "teal": ("Teal blue", "#5cb8d6"),
    "blue": ("Soft blue", "#7ba3ee"),
    "lavender": ("Lavender", "#a995e8"),
    "green": ("Sage green", "#86d4a8"),
    "amber": ("Warm amber", "#f2b980"),
}

LABELS = {"ready": "Get ready", "in": "Breathe in", "hold": "Hold", "out": "Breathe out",
          "rest": "Hold", "back": "Breathe normally"}


class Pattern(NamedTuple):
    name: str
    inhale: float       # seconds
    hold: float         # ... held after the in-breath
    exhale: float
    rest: float         # ... held after the out-breath (the last breath leaves this out: it ends on the out-breath)

    @property
    def cycle(self) -> float:
        return self.inhale + self.hold + self.exhale + self.rest

    def describe(self) -> str:
        parts = [f"in {self.inhale:g}", f"hold {self.hold:g}" if self.hold else "", f"out {self.exhale:g}",
                 f"hold {self.rest:g}" if self.rest else ""]
        return ", ".join(p for p in parts if p)


PATTERNS = {
    "calm": Pattern("Calm", 4, 0, 6, 0),
    "box": Pattern("Box", 4, 4, 4, 4),
    "478": Pattern("4-7-8", 4, 7, 8, 0),
}


def pattern_id(value) -> str | None:
    """The id of the pattern called `value` ("Calm", "box", "4-7-8", "4 7 8"), or None."""
    key = "".join(ch for ch in str(value or "").lower() if ch.isalnum())
    return key if key in PATTERNS else None


def breaths_for(pattern: Pattern, minutes: float) -> int:
    """How many breaths fit in the time (the nearest whole number, at least one)."""
    return max(1, int(minutes * 60 / pattern.cycle + 0.5))


def duration(pattern: Pattern, breaths: int) -> float:
    """Seconds from the first in-breath to the end of the last out-breath."""
    return breaths * pattern.cycle - pattern.rest


def ease(u: float) -> float:
    """0 to 1 with no sudden start or stop (a half cosine)."""
    u = 0.0 if u < 0 else 1.0 if u > 1 else u
    return (1 - math.cos(math.pi * u)) / 2


def _step(pattern: Pattern, t: float) -> tuple[str, float]:
    """Which part of a breath second `t` of it is, and how far into that part (0..1)."""
    if t < pattern.inhale:
        return "in", t / pattern.inhale
    t -= pattern.inhale
    if t < pattern.hold:
        return "hold", t / pattern.hold
    t -= pattern.hold
    if t < pattern.exhale:
        return "out", t / pattern.exhale
    t -= pattern.exhale
    return "rest", (t / pattern.rest) if pattern.rest else 1.0


def phase_at(age: float, pattern: Pattern, breaths: int) -> tuple[str, int]:
    """What the exercise is doing `age` seconds after the first in-breath began (negative before it):
    "ready", "in", "hold", "out", "rest" (held after the out-breath), "back" or "done"; and which breath."""
    end = duration(pattern, breaths)
    if age < 0:
        return "ready", 0
    if age >= end + TAIL:
        return "done", breaths
    if age >= end:
        return "back", breaths
    i = min(int(age // pattern.cycle), breaths - 1)
    return _step(pattern, age - i * pattern.cycle)[0], i + 1


def level(age: float, pattern: Pattern, breaths: int) -> float:
    """The brightness of the look as a part of the light's own brightness (FLOOR..1) `age` seconds
    after the first in-breath began. Before it the lights settle down to FLOOR (LEAD seconds); the in-breath
    eases up to 1, a hold stays, the out-breath eases down; after the last out-breath they rise
    again to 1 (TAIL seconds)."""
    span = 1 - FLOOR
    if age < 0:
        return 1.0 if age <= -LEAD else 1 - span * ease((age + LEAD) / LEAD)
    end = duration(pattern, breaths)
    if age >= end:
        return 1.0 if age >= end + TAIL else FLOOR + span * ease((age - end) / TAIL)
    i = min(int(age // pattern.cycle), breaths - 1)
    part, u = _step(pattern, age - i * pattern.cycle)
    if part == "in":
        return FLOOR + span * ease(u)
    if part == "hold":
        return 1.0
    if part == "out":
        return 1 - span * ease(u)
    return FLOOR


def defaults() -> dict:
    """The choice Home starts from when nothing was chosen before."""
    return {"pattern": DEFAULT_PATTERN, "minutes": DEFAULT_MINUTES, "color": DEFAULT_COLOR, "group": ""}


class BreatheTimer:
    def __init__(self, manager):
        self.manager = manager
        self.pattern = ""                   # the pattern's id; empty when it doesn't run
        self.minutes = 0
        self.breaths = 0
        self.color = ""                     # the calm color's id
        self.group = ""                     # "" = all lights, "pc", "room" or one of your groups
        self.started = 0.0                  # time.monotonic() when the first in-breath begins
        self.end_at = 0.0                   # ... when the lights are given back
        self._timing: tuple[float, Pattern, int] | None = None   # (started, pattern, breaths): what the engine reads
        self._lights: dict[str, tuple[dict, int]] = {}   # id -> (the light's look before, its change count after our change)
        self._preset = ""                   # the preset that was showing before
        self._count = 0                     # how many lights began breathing
        self._done_until = 0.0              # until when Home says "Done"
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self._timing is not None

    # ---- what the engine and the windows ask -----------------------------------------------------

    def snapshot(self, now: float) -> dict | None:
        """For the effect engine (ctx["breathe"]): how long the exercise has run, and the pattern."""
        run = self._timing
        if run is None:
            return None
        started, pattern, breaths = run
        return {"age": now - started, "pattern": pattern, "breaths": breaths}

    def describe(self, now: float | None = None) -> dict | None:
        """For Home, the tray and the phone: what it says now (None: nothing to show)."""
        with self._lock:
            now = time.monotonic() if now is None else now
            if not self.active:
                if self._done_until and now < self._done_until:
                    return {"phase": "done", "label": "Done", "text": "Your lights are back as they were.",
                            "pattern": "", "minutes": 0, "at": 0.0, "left": 0}
                return None
            pattern = PATTERNS[self.pattern]
            part, n = phase_at(now - self.started, pattern, self.breaths)
            left = max(1, math.ceil((self.end_at - now - LEAD - TAIL) / 60))     # (3 minutes say 3 at the start, not 4)
            text = f"{pattern.name} · breath {max(n, 1)} of {self.breaths} · {left} min left"
            return {"phase": part, "label": LABELS.get(part, "Breathe"), "text": text, "pattern": self.pattern,
                    "minutes": self.minutes, "color": self.color, "group": self.group, "breaths": self.breaths,
                    "breath": n, "left": left, "at": time.time() + (self.end_at - now)}

    def last(self) -> dict:
        """The choice made last time (or the defaults), with every part still valid."""
        m = self.manager
        base = {**defaults(), **(m.config["settings"].get("breathe_last") or {})}
        if base["pattern"] not in PATTERNS:
            base["pattern"] = DEFAULT_PATTERN
        try:
            base["minutes"] = int(base["minutes"])
        except (TypeError, ValueError):
            base["minutes"] = DEFAULT_MINUTES
        if base["minutes"] not in LENGTHS:
            base["minutes"] = DEFAULT_MINUTES
        if base["color"] not in COLORS:
            base["color"] = DEFAULT_COLOR
        group = base["group"] if isinstance(base["group"], str) else ""
        if group not in ("", "pc", "room"):
            group = m.find_group(group) or ""        # (a group that is gone: all lights)
        base["group"] = group
        return base

    # ---- start and stop --------------------------------------------------------------------------

    def start(self, pattern=DEFAULT_PATTERN, minutes=DEFAULT_MINUTES, color="", group="", now: float | None = None) -> None:
        m = self.manager
        key = pattern_id(pattern)
        if key is None:
            raise ValueError("Choose Calm, Box or 4-7-8")
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            minutes = 0
        if minutes not in LENGTHS:
            raise ValueError("Choose 1, 3, 5 or 10 minutes")
        color = str(color or DEFAULT_COLOR)
        if color not in COLORS:
            raise ValueError("Choose one of the calm colors")
        group = self._group(group)
        if not self._pick(group):
            raise ValueError("Switch some lights on first")
        now = time.monotonic() if now is None else now
        # these don't all decide what the lights look like (a focus break going green, a fade, the
        # next preset in turn): they stop, and the lights they hold are given back first
        m.cycle.cancel()
        m.wallpaper.cancel()
        m.focus.cancel()
        m.sleep.cancel()
        m.wake.cancel()
        m.newyear.cancel()
        with self._lock:
            if self.active:             # a new start begins again (from the lights as they were)
                self.cancel()
            ids = self._pick(group)
            if not ids:
                raise ValueError("Switch some lights on first")
            shape = PATTERNS[key]
            breaths = breaths_for(shape, minutes)
            with m.lock:
                before = {i: m.states[i].to_dict() for i in ids}
            self._preset = m.config["settings"].get("active_preset", "")
            self._count = len(ids)
            self.pattern, self.minutes, self.breaths, self.color, self.group = key, minutes, breaths, color, group
            self.started = now + LEAD
            self.end_at = self.started + duration(shape, breaths) + TAIL
            self._done_until = 0.0
            self._timing = (self.started, shape, breaths)       # (before the lights get the look: the first frame knows its time)
            log.info("Breathe: %s, %d breaths (%d min), %s, %d lights", shape.name, breaths, minutes, color, len(ids))
            # (not saved: if Glowstage stops meanwhile, the lights come back as they were; a pulse with
            # the music would make the look flicker)
            m._apply({i: {"mode": "effect", "effect": EFFECT, "color": COLORS[color][1], "pulse": 0} for i in ids},
                     preset="", save=False)
            self._lights = {i: (before[i], m.touches(i)) for i in ids}
            self._save_last()
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="breathe", daemon=True)
            self._thread.start()
        self._wake.set()
        m._changed()

    def start_last(self) -> None:
        """Start with the last choice (the tray, a hotkey, the phone)."""
        c = self.last()
        self.start(c["pattern"], c["minutes"], c["color"], c["group"])

    def cancel(self) -> None:
        """Stop: the lights go back to how they were."""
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
        """Stop breathing on these lights (something else takes them over, like away.py): the look
        they had before, for the ones that were breathing."""
        with self._lock:
            own = {i: self._lights.pop(i)[0] for i in list(ids) if i in self._lights}
            if own and not self._lights:
                self._end("the lights were switched off while you were away")
            return own

    # ---- the steps -------------------------------------------------------------------------------

    def _group(self, group) -> str:
        group = group.strip() if isinstance(group, str) else ""
        if group.lower() in ("pc", "room"):
            return group.lower()
        if not group:
            return ""
        found = self.manager.find_group(group)
        if found is None:
            raise ValueError("There's no such group")
        return found

    def _pick(self, group: str) -> list[str]:
        """The lights that breathe: the ones that are on and answering in all lights, the PC's or the
        room's lights, or one of your groups (never a light you leave alone)."""
        m = self.manager
        with m.lock:
            if not group:
                ids = m.targets()
            elif group in ("pc", "room"):
                ids = [i for i in m.targets() if (m.devices[i].group == "pc") == (group == "pc")]
            else:
                ids = m.targets(m.group_lights(group))
            return [i for i in ids if i in m.states and m.states[i].on and m.devices[i].online]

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
                if st is not None and st.mode == "effect" and st.effect == EFFECT:
                    repairs[i] = {**self._lights[i][0], "on": st.on, "brightness": st.brightness}
            for i in gone:
                del self._lights[i]
        if repairs:
            with m.cause("Breathing exercise"):
                m._apply(repairs, preset=m.config["settings"].get("active_preset", ""))

    def _put_back(self) -> None:
        """The lights that are still breathing, as they were before."""
        m = self.manager
        looks = {i: look for i, (look, _) in self._lights.items() if i in m.states}
        if looks:
            # (the preset that was showing is only showing again when every light is back to it)
            same = len(looks) == self._count
            with m.cause("Breathing exercise"):
                m.restore_looks(looks, self._preset if same else m.config["settings"].get("active_preset", ""), own=set(looks))
        self._lights = {}

    def tick(self, now: float | None = None) -> bool:
        """One look: did you change every light (then it's over), is it time to give the lights
        back? False once there is nothing left to watch."""
        m = self.manager
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self.active:
                if self._done_until and now >= self._done_until:
                    self._done_until = 0.0
                    m._changed()                # (Home stops saying "Done")
                return bool(self._done_until)
            if m.away.holding:
                return True                     # (the lights are left alone while you're away; the end waits for you)
            self._release()
            if not self._lights:
                self._end("every light was changed by hand")
                return False
            if now >= self.end_at:
                self._put_back()
                self._end("done", done_at=now)
            return True

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(POLL)
            self._wake.clear()
            try:
                if not self.tick():
                    return
            except Exception:
                log.exception("Breathe: a step failed")

    def _end(self, why: str, done_at: float | None = None) -> None:
        log.info("Breathe over: %s", why)
        self._timing = None
        self.pattern, self.color, self.group = "", "", ""
        self.minutes = self.breaths = 0
        self.started = self.end_at = 0.0
        self._lights = {}
        self._done_until = done_at + DONE_SHOW if done_at is not None else 0.0
        self.manager._changed()

    def _save_last(self) -> None:
        self.manager.config["settings"]["breathe_last"] = {"pattern": self.pattern, "minutes": self.minutes,
                                                           "color": self.color, "group": self.group}
        self.manager.config.save_soon()
