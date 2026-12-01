"""Dim when you're idle (Setup → Automatic; off until you switch it on): like a phone screen that dims
before it goes off. When nobody has touched the keyboard or mouse for 5, 10, 15 or 30 minutes, the PC's
lights (or all lights: the same choice as "When you step away") glide down to 10, 20, 30 or 50% of their
own brightness over a few seconds, and at the first key or mouse move they glide back to exactly what
they were.

How: a ceiling per light, the way the night limit works (night.py): each dimmed light gets `cap`
(devices/base.py), which Device.apply, the glide into a new color (manager.DeviceWorker) and the effects
(engine.py) keep to. The saved states and the states in memory are never touched, so a dim can't become
the new brightness: not after a restart, not in a preset you save, not in Undo. (The sleep timer steps
the real brightness instead and has to put it back; a ceiling has nothing to put back.) The ceiling for a
light is the lowest of this one and the night limit's (manager.cap_for), so at night a light never goes
above the night limit and a dim goes below it. A dim is a fraction of what the light shows now: with the
night limit at 30% on a light set to 100%, 20% dims it to 6%, not to 20% of 100.

Which lights: on, online, not hidden, in the scope you chose, and not
  - a light you leave alone, or the one OK to wake holds (manager.targets: they are yours, they stay as set);
  - a light that shows the muted microphone, that the internet is down, that rain is on the way, or a pulse
    or glow for a program (they keep their color: micmute.py, netwatch.py, rainwatch.py, attention.py), one
    that is flashing for Find a light, or one whose Balance window shows a test color. A light that starts
    showing one of those while dimmed is let go at the next look. The keys of a keyboard that show a lock,
    the volume and the like dim along with their keyboard, keeping their colors;
  - a light that moves with the music (a music look, the light show, "Pulse with the music"): dimming it
    would flatten what you chose to see and hear, so it stays as it is.

When it doesn't dim (it waits, and starts when this is over and you are still idle): a game or a video in
full screen (automations.full_screen, the check break reminders use), a call (calls.in_use), the light
show, the focus timer, the sleep timer, a wake-up, the breathing exercise, a countdown (a kitchen timer
or the new year), presets in turn, following the wallpaper, an automatic look, and while the lights are
off for you or just came back (away.py). The ones that matter to what you see start to dim only when none
of this holds; if one starts while the lights are dimmed (a call begins while you listen) they come back.

Hand-over with "When you step away" (away.py), in both orders:
  - dimmed first, then the screen goes off and away.py switches lights off: those lights are let go of the
    dim the moment away.py changes them (it goes through manager._apply, which tells us), so they go off
    from their dimmed look without a flash of full brightness, and coming back switches them on at their
    own brightness. Dimmed lights away.py leaves on (the other choice of scope) stay dimmed until you
    touch the keys or mouse;
  - away first, then idle: lights that are off aren't dimmed, and nothing starts while away.py holds the lights.
On return everything is as it was before either.

A change to a light by anything else while it is dimmed (a slider, a preset, a schedule, the phone, a
timer starting) is that light's own new look: it is let go of the dim, shown as it is set, and kept. Every
change passes manager._apply, which tells us at once (not at the next look), so a slider doesn't show the
dim for a moment first. Once let go, a light is not dimmed again until you've touched the keys or mouse
and been idle again: switching a light on from your phone doesn't dim it five seconds later.

"Why did my lights change?": a dim is not a change to the lights' looks (nothing is saved, no Undo step),
so it is told like the internet being down: two signals (manager.note, kind "signal"), "Dimmed: you were
away from the keys for 10 minutes" when it starts and "Back at their own brightness" when it ends, each
naming the lights. Undo never goes to or past them.

It looks every 5 seconds while it waits, and every half second while lights are dimmed, so the return is
quick. No per-frame work. (GetLastInputInfo through updater.idle_seconds, as break reminders do.)
"""

from __future__ import annotations

import logging
import threading
import time

from . import calls
from .effects import HEARING_EFFECTS

log = logging.getLogger(__name__)

AFTER = (5, 10, 15, 30)         # minutes without input, as offered (0: off)
LEVELS = (10, 20, 30, 50)       # percent of their own brightness the lights dim to
SCOPES = ("pc", "all")          # the PC's lights, or all lights (as away.py)
DEFAULT_LEVEL = 20
KEYS = ("idle_dim", "idle_dim_lights", "idle_dim_level")

POLL = 5.0              # seconds between two looks while nothing is dimmed
WATCH = 0.5             # ... while lights are dimmed: the return should feel at once
STEPS = 4               # the glide down: this many steps ...
STEP_EVERY = 1.0        # ... this many seconds apart (a few seconds in all)
HOLD_EVERY = 5.0        # seconds between two looks at what holds a dim (the registry and the like are not read twice a second)


def _int(value):
    """A whole number from a number or a text of digits (the window's lists give texts), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and value == int(value):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def clean_after(value) -> int:
    """The minutes if one of those offered, else 0 (off). The file can be edited by hand."""
    n = _int(value)
    return n if n in AFTER else 0


def clean_lights(value) -> str:
    return value if isinstance(value, str) and value in SCOPES else "pc"


def clean_level(value) -> int:
    n = _int(value)
    return n if n in LEVELS else DEFAULT_LEVEL


def check(key: str, value):
    """A value from the window for one of the three settings, checked: what is saved. ValueError when it isn't one offered."""
    if key == "idle_dim":
        if value in (None, "", 0, "0", False):
            return 0
        n = _int(value)
        if n not in AFTER:
            raise ValueError("Choose one of the times offered")
        return n
    if key == "idle_dim_lights":
        if not isinstance(value, str) or value not in SCOPES:
            raise ValueError("Choose which lights from the list")
        return value
    n = _int(value)
    if n not in LEVELS:
        raise ValueError("Choose one of the levels offered")
    return n


def reacts_to_music(st) -> bool:
    """Does this look move with the sound (a music look, the light show, or Pulse with the music)?"""
    return bool(st.on and ((st.mode == "effect" and (st.effect in HEARING_EFFECTS or st.pulse > 0)) or st.pulses_plain))


class IdleDim:
    def __init__(self, manager, clock=time.monotonic, idle=None, call_check=None, screen=None):
        self.manager = manager
        self._clock = clock
        self._idle = idle                   # () -> seconds since the last key or mouse move, or None
        self._call_check = call_check       # () -> truthy while the camera or microphone is in use
        self._screen = screen               # () -> "game", "video" or None
        self._lock = manager.lock           # (the manager's own: _apply tells us about a change while it holds it)
        self._lights: dict[str, dict] = {}  # dimmed light -> {"base": brightness it showed, "touch": its change count}
        self._step = 0                      # how far down the glide is (0..STEPS)
        self._level = DEFAULT_LEVEL
        self._next_step = 0.0
        self._next_hold = 0.0
        self._armed = True                  # a dim may start: input was seen since the last one
        self._held = ""                     # what holds a dim now (logged when it changes)
        self._dirty = False                 # a dim started or ended: the manager's listeners are told after the lock is let go
        self._wake = threading.Event()
        self._stop = threading.Event()

    # ---- the setting ---------------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        s = self.manager.config["settings"]
        return {"after": clean_after(s.get("idle_dim")), "lights": clean_lights(s.get("idle_dim_lights")),
                "level": clean_level(s.get("idle_dim_level"))}

    @property
    def active(self) -> bool:
        """Lights are dimmed now."""
        return bool(self._lights)

    def summary(self) -> str:
        s = self.settings
        if not s["after"]:
            return "off"
        return f"on (after {s['after']} min, {'all lights' if s['lights'] == 'all' else 'PC lights'}, to {s['level']}%" + ("; dimmed" if self._lights else "") + ")"

    def changed(self) -> None:
        """The setting changed: look right away (switched off: the lights come back)."""
        self._wake.set()

    # ---- what the lights get ----------------------------------------------------------------------

    def cap_for(self, dev_id: str) -> int | None:
        """The ceiling for one light from this dim (None: none). Asked with the manager's lock held or not."""
        with self._lock:
            v = self._lights.get(dev_id)
            if v is None or self._step <= 0 or dev_id in self.manager.left_alone_ids():
                return None
            f = self._level / 100
            return max(1, round(v["base"] * (1 - (1 - f) * self._step / STEPS)))

    def touched(self, dev_id: str) -> None:
        """manager._apply: this light is being changed by something (a slider, a preset, a schedule, away.py): it is its
        own again, with no ceiling from here, before its new look is sent. Not sent again here: the change is."""
        with self._lock:
            if self._lights.pop(dev_id, None) is None:
                return
            dev = self.manager.devices.get(dev_id)
            if dev is not None:
                dev.cap = self.manager.cap_for(dev_id)
            if not self._lights:
                self._step = 0

    # ---- looking -----------------------------------------------------------------------------------

    def _idle_now(self):
        try:
            if self._idle is None:
                from .updater import idle_seconds
                idle = idle_seconds()
            else:
                idle = self._idle()
        except Exception:
            return None
        return float(idle) if isinstance(idle, (int, float)) and not isinstance(idle, bool) else None

    def _holds(self, dimmed: bool) -> str:
        """What keeps a dim from starting (or, while dimmed, makes the lights come back): "" for nothing. Cheap checks first."""
        m = self.manager
        checks = [("the light show", m.show_running), ("the focus timer", lambda: m.focus.active),
                  ("the sleep timer", lambda: m.sleep.active), ("a wake-up", lambda: m.wake.active), ("a slow change to a preset", lambda: m.glide.active),
                  ("the breathing exercise", lambda: m.breathe.active), ("a countdown", lambda: m.countdown.active),
                  ("the new year countdown", lambda: m.newyear.active), ("presets in turn", lambda: m.cycle.active),
                  ("following the wallpaper", lambda: m.wallpaper.active), ("an automatic look", lambda: m.automations.active)]
        if not dimmed:      # (once dimmed, the lights away.py leaves on stay dimmed: that is the hand-over)
            checks.insert(0, ("you being away", lambda: m.away.holding))
        checks += [("a full-screen game or video", self._full_screen), ("a call", self._on_call)]
        for why, check_ in checks:
            try:
                if check_():
                    return why
            except Exception:
                log.debug("Dim when idle: couldn't look at %s", why, exc_info=True)
        return ""

    def _full_screen(self) -> bool:
        if self._screen is not None:
            return self._screen() in ("game", "video")
        from .automations import full_screen
        return full_screen()[0] in ("game", "video")

    def _on_call(self) -> bool:
        return bool((self._call_check or calls.in_use)())

    def tick(self) -> None:
        """One look (below). The window, the tray and the phone are told of a dim or its end after the manager's lock is
        let go: they take locks of their own, and a thread holding one of those while it waits for ours would be stuck."""
        try:
            self._look()
        finally:
            with self._lock:
                dirty, self._dirty = self._dirty, False
            if dirty:
                self.manager._changed()

    def _look(self) -> None:
        """One look: dim when you have been idle long enough and nothing holds it, glide on, or bring the lights back."""
        now = self._clock()
        s = self.settings
        if not s["after"]:
            with self._lock:
                self._armed = True
                if self._lights:
                    self._restore("it was switched off")
            return
        idle = self._idle_now()
        if idle is None:
            return
        if idle < s["after"] * 60:
            with self._lock:
                self._armed = True
                self._held = ""
                if self._lights:
                    self._restore("you're back")
            return
        dimmed = bool(self._lights)
        if not dimmed and not self._armed:
            return                  # (this stretch of idle time has had its dim: lights let go of stay as they are)
        why = ""
        if not dimmed or now >= self._next_hold:
            self._next_hold = now + HOLD_EVERY
            why = self._holds(dimmed)       # (outside the lock: it reads the registry and the screen)
        with self._lock:
            if self._lights:
                if why:
                    self._restore(why)
                else:
                    self._watch(now)
            elif why:
                if why != self._held:
                    log.info("Dim when idle: waiting for %s", why)
                self._held = why
            else:
                self._held = ""
                self._start(now, s)

    def _eligible(self, scope: str) -> dict[str, int]:
        """The lights that dim, with the brightness each shows now. Under the lock."""
        m = self.manager
        night = m.night.applied
        out = {}
        for i in m.targets():           # (visible, and not one you leave alone or OK to wake holds)
            dev, st = m.devices.get(i), m.states.get(i)
            if dev is None or st is None or not st.on or not dev.online:
                continue
            if scope == "pc" and dev.group != "pc":
                continue
            if self._covered(i) or reacts_to_music(st):
                continue
            top = m.battery.cap_for(i)      # (on battery the PC's lights already dim, or are off: this goes down from there)
            if top == 0:
                continue
            out[i] = min(b for b in (st.brightness, night, top) if b is not None)
        return out

    def _covered(self, dev_id: str) -> bool:
        """The light shows something that keeps its color: the muted microphone, busy, no internet, rain, a program's pulse or glow,
        a flash for Find a light, a Balance test color."""
        m = self.manager
        painted = {m.micmute.painted, m.busy.painted, m.netwatch.painted, m.rainwatch.painted, m.airwatch.painted, m.battery.painted}
        return (dev_id in painted or dev_id in m.attention.painted or dev_id in m._identifying
                or dev_id in getattr(m, "_white", {}))

    def _start(self, now: float, s: dict) -> None:
        m = self.manager
        if self._stop.is_set():
            return                      # (closing: a look that was already under way must not dim after the lights were given back)
        self._armed = False           # (this stretch of idle time gets its dim, whether or not a light is there to dim)
        low = s["level"] / 100
        ids = {i: b for i, b in self._eligible(s["lights"]).items() if max(1, round(b * low)) < b}
        if not ids:
            return
        self._level, self._step, self._next_step = s["level"], 1, now + STEP_EVERY
        self._lights = {i: {"base": b, "touch": m.touches(i)} for i, b in ids.items()}
        log.info("Dim when idle: %d lights to %d%% after %d minutes", len(ids), s["level"], s["after"])
        self._send(list(ids), step=STEPS > 1)     # (a Wi-Fi bulb waits for the last step: one command)
        m.note(f"Dimmed: you were away from the keys for {s['after']} minutes", "Dim when idle", ids, kind="signal")
        self._dirty = True        # (the window and the rest are told by tick, once the lock is let go)

    def _watch(self, now: float) -> None:
        """Lights that are dimmed: let go of the ones that changed or began to show something, and glide a step further."""
        m = self.manager
        gone = [i for i in self._lights
                if i not in m.devices or i not in m.states or not m.states[i].on or m.touches(i) != self._lights[i]["touch"]
                or i in m.left_alone_ids() or self._covered(i) or reacts_to_music(m.states[i])]
        if gone:
            moved = [i for i in gone if i in m.devices and i in m.states and m.touches(i) == self._lights[i]["touch"]]
            for i in gone:
                self._lights.pop(i, None)
                if i in m.devices:
                    m.devices[i].cap = m.cap_for(i)
            self._send(moved)       # (the ones nothing changed: they get their own look back; the rest already have a new one on the way)
        if not self._lights:
            self._step = 0
            return
        if self._step < STEPS and now >= self._next_step:
            self._step += 1
            self._next_step = now + STEP_EVERY
            # (a Wi-Fi bulb or a bridge glides by itself: it gets the last step only, one command instead of four)
            self._send(list(self._lights), step=self._step < STEPS)

    def _steps_itself(self, dev_id: str) -> bool:
        """A light that takes many quick updates (OpenRGB, the keyboard, DMX: `fades`) or that is drawn every frame
        follows each step of the glide down; the others get only where it ends."""
        dev = self.manager.devices.get(dev_id)
        return dev is not None and bool(getattr(dev, "fades", False) or dev.streaming)

    def _send(self, ids: list[str], step: bool = False) -> None:
        """Give these lights the ceiling of now and send the lights that need it their look again: they glide where they can.
        A light that is drawn by the effects engine reads its ceiling by itself every frame. On a step of the glide down
        (`step`), a light that glides by itself (a Wi-Fi bulb, a bridge) keeps the new ceiling for whatever is sent to it
        next but isn't sent anything: it gets one command, at the last step."""
        m = self.manager
        again = []
        for i in ids:
            dev, st, worker = m.devices.get(i), m.states.get(i), m.workers.get(i)
            if dev is None or st is None:
                continue
            dev.cap = m.cap_for(i)
            if step and not self._steps_itself(i):
                continue
            if worker is not None and st.on and dev.online and not (dev.streaming and (st.mode == "effect" or st.pulses_plain)):
                again.append((worker, m.micmute.effective(i, st)))
        for worker, state in again:
            worker.submit(state)

    def _restore(self, why: str) -> None:
        """Every dimmed light glides back to its own look."""
        m = self.manager
        ids = list(self._lights)
        self._lights, self._step = {}, 0
        self._send(ids)
        log.info("Dim when idle: %d lights back (%s)", len(ids), why)
        if ids:
            m.note("Back at their own brightness", "Dim when idle", ids, kind="signal")
        self._dirty = True

    def wake(self) -> bool:
        """Bring the lights back without a key press (the phone's "Bring them back"): they glide back exactly as they
        do when you touch the keys, and the dim waits for a new stretch of idle time (`_armed` is only set again once
        input was seen), so it doesn't start again five seconds later. False when nothing was dimmed."""
        with self._lock:
            if not self._lights:
                return False
            self._armed = False
            self._restore("brought back from the phone")
            self._dirty = False     # (told right here)
        self.manager._changed()     # (told after the lock is let go, like tick does)
        return True

    # ---- the thread ------------------------------------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._run, name="idle-dim", daemon=True).start()

    def stop(self) -> None:
        """Glowstage is closing: lights that are dimmed get their own look back. A ceiling lives only in memory, so a
        network light would otherwise stay as dim as it was until Glowstage runs again."""
        self._stop.set()
        self._wake.set()
        with self._lock:
            if self._lights:
                if getattr(self.manager, "lights_off_for_shutdown", False):
                    # Windows is shutting down and the PC's lights were switched off for it: their looks sent back now
                    # would light them again. Nothing is left to give back (the ceiling lives only in memory).
                    ids, self._lights, self._step = list(self._lights), {}, 0
                    for i in ids:
                        dev = self.manager.devices.get(i)
                        if dev is not None:
                            dev.cap = self.manager.cap_for(i)
                else:
                    self._restore("Glowstage is closing")
            self._dirty = False

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Dim when idle: a look failed")
            self._wake.wait(WATCH if self._lights else POLL)
            self._wake.clear()
