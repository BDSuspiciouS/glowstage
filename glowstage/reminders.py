"""Break reminders (Setup → Schedule; each one off until you switch it on): when you've been at the PC for
a long time your lights remind you, softly, to rest. Three kinds, each with its own interval:

  - Look away (the 20-20-20 rule): every 20, 30 or 45 minutes of use, one very soft pulse in a calm teal:
    look at something far away for 20 seconds.
  - Stand up and move: every 30, 45, 60 or 90 minutes of use, two soft pulses in a warm amber.
  - Drink some water: every 60, 90 or 120 minutes of use, two soft pulses in a sky blue.

The pulse is the one of `Glowstage.exe --flash` and the countdown (attention.notify, attention.py), on
the lights you choose: all of them or one of your groups (or one light). "Soften flashes" (Setup) makes
it slower and softer, as it does for every pulse; a light that is off, offline or that you leave alone
doesn't pulse. The colors are teal, amber and sky blue: none of them depends on telling red from green, so
they work with "Color-blind friendly signals" (signals.py) as they are, and the kinds also differ in how
often they pulse (one against two).

What counts is use, not the clock on the wall. Time while you're away (the PC is locked, its screen is
off or it sleeps: away.py) or while there has been no key or mouse move for 5 minutes (the same
GetLastInputInfo the updater uses, updater.idle_seconds) doesn't count. Coming back after being away or
idle for 5 minutes or more starts every reminder from zero: that was your break. A shorter time away (the
PC locked for a minute) is simply not counted; a minute or two without touching the keyboard still is.

A reminder that is due waits while something else has the lights or your attention, and then shows once
(not a pile-up of the ones that were missed):
  - quiet hours (quiet.py), a call (camera or microphone in use: calls.py), the light show, the focus
    timer (it has its breaks of its own) and a game or a video in full screen (automations.full_screen,
    the check "Not while a game runs full screen" uses). OK to wake's lamp simply doesn't pulse (a held
    light, like one you leave alone), the other lights do;
  - you being away or idle: it shows when you're back at the PC, unless that was a break of 5 minutes,
    which makes it unneeded.
Two kinds due at the same moment show one after the other, 10 seconds apart, never at once. When no
light can show one (all lights are off or left alone) it is skipped: the counting starts again.
The Try it buttons in Setup always show their pulse, whatever holds the rest, and don't touch the counting.

Nothing is saved but the settings: after a restart the counting starts from zero. It has a thread only
while at least one kind is on (it looks every 5 seconds), and the manager stops it when the app stops.
The pulses don't go through the lights' own change (they are not a look that is saved), so, like every
pulse, they are in "Why did my lights change?" as a pulse ("Break reminder: stand up and move"), one entry each, with no Undo step.
"""

from __future__ import annotations

import logging
import threading
import time

from . import calls
from .attention import clean_lights, telling

log = logging.getLogger(__name__)

SETTING = "break_reminders"
KINDS = ("look", "stand", "water")      # the order they show in when more are due
# per kind: title, the minutes offered (the first is the usual one unless `default` says), the pulse and what it says
SPEC = {
    "look": {"title": "Look away", "choices": (20, 30, 45), "default": 20, "color": "#3fc8b4", "rounds": 1,
             "what": "look at something far away for 20 seconds"},
    "stand": {"title": "Stand up and move", "choices": (30, 45, 60, 90), "default": 60, "color": "#ffb347", "rounds": 2,
              "what": "stand up and move around"},
    "water": {"title": "Drink some water", "choices": (60, 90, 120), "default": 60, "color": "#6cb8ff", "rounds": 2,
              "what": "drink some water"},
}
DEFAULT = {**{k: {"on": False, "every": SPEC[k]["default"]} for k in KINDS}, "lights": ""}
REST = 300.0            # seconds away or without input after which the counting starts again (and none of it counts)
POLL = 5.0              # seconds between two looks
STALL = 30.0            # seconds between two looks that mean the PC slept or the thread was frozen: not use
SPACING = 10.0          # seconds between two reminders that were due together


def _every(value, kind: str):
    """The interval if it is one of the minutes offered for `kind`, else None."""
    ok = isinstance(value, int) and not isinstance(value, bool) and value in SPEC[kind]["choices"]
    return value if ok else None


def clean(raw) -> dict:
    """The setting as saved. The file can be edited by hand: anything that isn't right is the default."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    for kind in KINDS:
        part = raw.get(kind) if isinstance(raw.get(kind), dict) else {}
        every = _every(part.get("every"), kind)
        out[kind] = {"on": part.get("on") is True, "every": every if every is not None else SPEC[kind]["default"]}
    lights = raw.get("lights")
    out["lights"] = lights if isinstance(lights, str) and len(lights) <= 200 else ""
    return out


def hint(kind: str, every: int) -> str:
    """The line under a kind in Setup."""
    return f"Every {every} minutes at the PC: {SPEC[kind]['what']}."


class Reminders:
    def __init__(self, manager, clock=time.monotonic, idle=None, call_check=None, screen=None):
        self.manager = manager
        self._clock = clock
        self._idle = idle                   # () -> seconds since the last key or mouse move, or None
        self._call_check = call_check       # () -> truthy while the camera or microphone is in use
        self._screen = screen               # () -> "game", "video" or None
        self._used = {k: 0.0 for k in KINDS}        # seconds of use since the last reminder (or the last break)
        self._due = {k: False for k in KINDS}       # its time has come and it waits to be shown
        self._last: float | None = None             # when we last looked
        self._away = 0.0                            # seconds away or idle so far
        self._next_show = 0.0                       # the earliest a next reminder may show
        self._held = ""                             # what holds a due reminder now (logged when it changes)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the setting ---------------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return clean(self.manager.config["settings"].get(SETTING))

    @property
    def active(self) -> bool:
        """At least one kind is on."""
        s = self.settings
        return any(s[k]["on"] for k in KINDS)

    def configure(self, look, stand, water, lights) -> None:
        """Save the setting (checked first) and use it right away. Each kind is {"on": bool, "every": minutes}."""
        m = self.manager
        out: dict = {}
        for kind, part in zip(KINDS, (look, stand, water)):
            if not isinstance(part, dict):
                raise ValueError("Choose one of the intervals offered")
            every = _every(part.get("every"), kind)
            if every is None:
                raise ValueError("Choose one of the intervals offered")
            out[kind] = {"on": part.get("on") is True, "every": every}
        out["lights"] = clean_lights(lights, [g["name"] for g in m.my_groups()], m.devices)
        with self._lock:
            m.config["settings"][SETTING] = out
            m.config.save_soon()
            for kind in KINDS:
                if not out[kind]["on"]:
                    self._used[kind], self._due[kind] = 0.0, False
        self.start()
        m._changed()

    def lights(self) -> list[str] | None:
        """The ids to hand attention.notify: None is every light. A group or light that is gone is all lights."""
        m = self.manager
        try:
            pick = clean_lights(self.settings["lights"], [g["name"] for g in m.my_groups()], m.devices)
        except ValueError:
            return None
        if pick.startswith("group:"):
            return list(m.group_lights(pick[6:]))
        if pick.startswith("light:"):
            return [pick[6:]]
        return None

    def describe(self) -> dict:
        s = self.settings
        kinds = [{"key": k, "title": SPEC[k]["title"], "on": s[k]["on"], "every": s[k]["every"],
                  "choices": list(SPEC[k]["choices"]), "color": SPEC[k]["color"], "hint": hint(k, s[k]["every"])}
                 for k in KINDS]
        try:
            pick = clean_lights(s["lights"], [g["name"] for g in self.manager.my_groups()], self.manager.devices)
        except ValueError:
            pick = ""
        return {"on": any(k["on"] for k in kinds), "kinds": kinds, "lights": pick,
                "groups": [g["name"] for g in self.manager.my_groups()]}

    # ---- the pulse -----------------------------------------------------------------------------

    def _pulse(self, kind: str, by: str = "Break reminders") -> int:
        """Show a kind's pulse now; how many lights pulsed. ValueError when none can."""
        spec = SPEC[kind]
        with telling(f"Break reminder: {spec['title'].lower()}", by):
            return self.manager.attention.notify(spec["color"], self.lights(), spec["rounds"])

    def try_now(self, kind) -> None:
        """Try it: the pulse of this kind now, whether or not it is on and whatever holds the real ones."""
        if not isinstance(kind, str) or kind not in SPEC:
            raise ValueError("Choose one of the reminders")
        self._pulse(kind, "Try it in Setup")

    # ---- the steps -----------------------------------------------------------------------------

    def start(self) -> None:
        """From the start of the app and whenever the setting changes: a thread while a kind is on."""
        with self._lock:
            if self._stop.is_set() or not self.active:
                return
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="reminders", daemon=True)
                self._thread.start()
        self._wake.set()

    def stop(self) -> None:
        """The app stops: the thread ends."""
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if not self.active:
                    self._thread = None     # (decided under the lock start() takes: a kind switched on now isn't lost)
                    self._last = None
                    return
            try:
                self.tick()
            except Exception:
                log.exception("Break reminders: a step failed")
            self._wake.wait(POLL)
            self._wake.clear()
        with self._lock:
            self._thread = None

    def _present(self) -> tuple[bool, float]:
        """Are you at the PC (not away, input within 5 minutes), and the seconds without input."""
        m = self.manager
        try:
            away = bool(m.away.active)
        except Exception:
            away = False
        try:
            if self._idle is None:
                from .updater import idle_seconds
                idle = idle_seconds()
            else:
                idle = self._idle()
        except Exception:
            idle = None
        idle = float(idle) if isinstance(idle, (int, float)) else 0.0
        return (not away and idle < REST), idle

    def _holds(self) -> str:
        """What keeps a reminder from showing now ("" for nothing). The cheap checks go first."""
        m = self.manager
        checks = (("quiet hours", lambda: m.quiet.active()),
                  ("the focus timer", lambda: m.focus.active),
                  ("the light show", lambda: m.show_running()),
                  ("a full-screen game or video", self._full_screen),
                  ("a call", self._on_call))
        for why, check in checks:
            try:
                if check():
                    return why
            except Exception:
                log.debug("Break reminders: couldn't look at %s", why, exc_info=True)
        return ""

    def _full_screen(self) -> bool:
        if self._screen is not None:
            return self._screen() in ("game", "video")
        from .automations import full_screen
        return full_screen()[0] in ("game", "video")

    def _on_call(self) -> bool:
        return bool((self._call_check or calls.in_use)())

    def _reset(self) -> None:
        for kind in KINDS:
            self._used[kind], self._due[kind] = 0.0, False

    def tick(self, now: float | None = None) -> str | None:
        """One look: count the time of use, mark the kinds whose time has come and show one of them if nothing
        holds it back. The kind that was shown, or None."""
        now = self._clock() if now is None else now
        with self._lock:
            s = self.settings
            on = [k for k in KINDS if s[k]["on"]]
            if not on:
                self._reset()
                self._last = None
                return None
            dt = 0.0 if self._last is None else max(0.0, now - self._last)
            self._last = now
            present, idle = self._present()
            stalled = dt > STALL            # (the PC slept, or the thread was frozen: we don't know what you did)
            if stalled or not present:
                self._away += dt
            if not present:
                self._away = max(self._away, idle)
            if self._away >= REST:
                if any(self._used.values()) or any(self._due.values()):
                    log.info("Break reminders: you had a break, counting from zero")
                self._reset()
            if present:
                self._away = 0.0
            for kind in KINDS:
                if kind not in on:
                    self._used[kind], self._due[kind] = 0.0, False
                    continue
                if present and not stalled and not self._due[kind]:
                    self._used[kind] += dt
                if not self._due[kind] and self._used[kind] >= s[kind]["every"] * 60:
                    self._due[kind] = True
            due = [k for k in KINDS if self._due[k]]
            if not due or not present or now < self._next_show:
                return None
            why = self._holds()
            if why:
                if why != self._held:
                    log.info("Break reminders: waiting for %s", why)
                self._held = why
                return None
            self._held = ""
            kind = due[0]
        shown = True
        try:
            self._pulse(kind)
            log.info("Break reminder: %s", SPEC[kind]["title"].lower())
        except ValueError as e:
            shown = False
            log.info("Break reminder %s: no light could show it: %s", SPEC[kind]["title"].lower(), e)
        except Exception:
            shown = False
            log.exception("Break reminders: the pulse failed")
        with self._lock:
            self._used[kind], self._due[kind] = 0.0, False
            if shown:
                self._next_show = now + SPACING
        return kind if shown else None
