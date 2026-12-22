"""I'm busy: one light that tells the house not to disturb you (Setup → Automatic: "Show when I'm busy").

For a home office: one light you pick (by the door, on the desk) shows a steady red while you say you're busy, and,
if you like, a soft green when you say you're free. It is dark when you haven't said anything.

You say it from the tray ("I'm busy", "Busy for 30 minutes", "Busy for an hour", "I'm free"), from Ctrl+K ("busy",
"busy 45", "free"), with a hotkey of your own (Setup → Keyboard → Change keys, no key until you give it one), from the
phone remote (one button that switches between busy and free) and with a link for a Stream Deck: /do/busy,
/do/busy/30 and /do/free (remote.py, with the same key as every other link).

  - A busy for a number of minutes (1 to 480) ends by itself, and the light goes back to its own look. A busy
    without a time lasts until you say you're free. The end of a timed busy is not "free": you haven't said
    anything again, so the light goes dark (or back to its own look) and does not turn green.
  - "Show busy while I'm on a call": while a program uses the camera or the microphone (calls.py, the same read-only
    look as "When your camera or microphone is on") the light is busy, and it goes back when the call ends. What you
    say yourself wins over the call: a busy of your own stays after the call is over, and an "I'm free" said during a
    call keeps the light free until that call is over (the next call is busy again).
  - The color is a steady red at the light's own brightness (never below 25%, so a dim lamp still shows it), "free" a
    soft green at most 40% of the light. With "Color-blind friendly signals" they are the vermillion and the blue of
    signals.py. Nothing is sent over the network and nothing is saved: after a restart of Glowstage nobody is busy.
    (A busy that survived a restart would keep telling the house "do not disturb" for someone who has left, and
    Glowstage restarts by itself for updates when nobody uses the PC. Say it again: it is one key.)
  - "Why did my lights change?" gets entries, marked as signals with no Undo step: "Busy until 15:30" (or "Busy", or
    "Busy: on a call"), "Free", and "No longer busy" when a timed busy or a call ends. Not one for every look.

The rules of a held light, the way micmute.py holds the light that shows a muted microphone:
the light's worker is handed a plain color and, afterwards, the light's real state again (nothing is saved: the look
simply continues). While the light is ours, manager.stream_targets skips it, so a look that is drawn every frame
doesn't draw over it, and the night limit applies to it like to anything else (manager.py asks effective()). Its place
in the chain of overlays on one light is right after the microphone's mute: the mute wins, then this, then "internet
is down" (netwatch.py), rain (rainwatch.py), the low battery (battery.py) and a program's pulse (attention.py). The
ones behind this one wait without sending anything and show the moment this one lets go (the manager's effective()
chain asks micmute, then this, then netwatch ...), never the light's own look in between. Where this goes further:
  - a light that is off is switched on (micmute.py does the same; netwatch.py, rain and the battery don't): the whole
    point is to be seen, and a light that is dark when you are busy tells the house you are free. When you are free again it
    goes back to its own state, which is off;
  - a light you leave alone is not used, even when you picked it (the same rule as micmute.py);
  - a change you make to the light yourself shows at once, as with the mute; the color comes back the next time you
    say you're busy.

It can't get stuck: choosing no light, another light, the app stopping, "I'm free" and the end of a timed busy all give
the light back at once.

It has a thread only while it needs one: a timed busy that is running, or the call option with a light chosen.
"""

from __future__ import annotations

import logging
import threading
import time

from . import calls, signals
from .colors import RGB, rgb_to_hex
from .netwatch import clean_light

log = logging.getLogger(__name__)

MINUTES = (1, 480)          # what "busy for ..." takes: a minute to eight hours
CHOICES = (30, 60)          # what the tray and the phone offer (minutes)
POLL = 1.0                  # seconds between two looks at the clock of a timed busy
CALL_POLL = 3.0             # ... and at which programs use the camera or the microphone (that one reads the registry)
BUSY_LEAST = 25             # the busy red is never dimmer than this (percent) ...
FREE_MOST = 40              # ... and the free green never brighter than this (or than the light's own brightness) ...
FREE_LEAST = 10             # ... nor dimmer than this


def clean_minutes(value) -> int | None:
    """None (no time: busy until you say you're free) or a whole number of minutes from 1 to 480 (a number, or text
    that is one); ValueError otherwise."""
    if value is None or value == "":
        return None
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


def clock_text(wall: float) -> str:
    """15:30, in this PC's time."""
    return time.strftime("%H:%M", time.localtime(wall))


class Busy:
    def __init__(self, manager, in_call=None, clock=None, wall=None, threaded: bool = True):
        self.m = manager
        self._in_call = in_call or (lambda: bool(calls.in_use()))
        self._clock = clock or time.monotonic
        self._wall = wall or time.time
        self._threaded = threaded
        self.said = ""                      # what you said: "" (nothing), "busy" or "free"
        self._until: tuple[float, float] | None = None    # when a timed busy ends (monotonic, wall clock)
        self.on_call = False                # a program uses the camera or the microphone (only asked while the option is on)
        self._call_at = -1e9                # when the programs were asked last
        self._free_for_call = False         # "free" was said during a call: it holds until that call is over
        self.lit = ""                       # what is shown now: "" (nothing), "busy" or "free"
        self.shown = ""                     # ... what the painted light was handed
        self.painted: str | None = None     # the light that shows it now (its id)
        self._blind = False                 # the "Color-blind friendly signals" setting as the last look found it
        self._told = ""                     # the line "Why did my lights change?" was told for what is shown
        self._ended = ""                    # why a busy ended: "timer" or "call" (for the words of its end)
        self._announced: tuple = (False, False)   # what a listener was last told: (busy, can be set)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def light_id(self) -> str:
        light = clean_light(self.settings.get("busy_light"))
        return light if light in self.m.devices else ""

    def call_option(self) -> bool:
        return bool(self.settings.get("busy_call"))

    def free_option(self) -> bool:
        return bool(self.settings.get("busy_free"))

    def key_option(self) -> bool:
        """Does busy show on a key of a keyboard (signalkeys.py)? That counts as using it, with or without a light."""
        keys = getattr(self.m, "signalkeys", None)
        return bool(keys is not None and keys.uses("busy"))

    def wanted(self) -> bool:
        return bool(self.light_id()) or self.key_option()

    def color(self, kind: str) -> RGB:
        return signals.rgb(kind, self.m)        # (red or vermillion; green or blue)

    # ---- the thread -----------------------------------------------------------------------

    def start(self) -> None:
        self.sync()

    def _needs_thread(self) -> bool:
        return self.wanted() and (self.call_option() or self._until is not None)

    def sync(self) -> None:
        """Start the watcher when it's needed. Cheap: called whenever the lights or the settings change."""
        if self._stop.is_set() or not self._threaded or not self._needs_thread():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="busy", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """A setting changed: start or stop watching, and move the light now."""
        self.sync()
        with self._lock:
            if self._stop.is_set():
                return
            if not self.wanted():
                self._reset()
            else:
                self._look(force=True)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._reset()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._guard:
                if not self._needs_thread():
                    self._thread = None
                    break
            try:
                self.poll()
            except Exception:
                log.exception("busy light: a look failed")
            self._stop.wait(POLL)

    # ---- what you say ---------------------------------------------------------------------

    def _need_light(self) -> None:
        if not self.wanted():
            raise ValueError("Choose a light for busy first (Setup, Automatic), or a key for it (Setup, Keyboard)")

    def busy(self, minutes=None) -> str:
        """I'm busy: until you say you're free, or for this many minutes (1 to 480). Returns the words for it."""
        minutes = clean_minutes(minutes)
        self._need_light()
        with self._lock:
            now, wall = self._clock(), self._wall()
            self.said, self._free_for_call, self._ended = "busy", False, ""
            self._until = (now + minutes * 60, wall + minutes * 60) if minutes else None
            self._look(force=True)
            text = self.line()
        self.sync()
        return text

    def free(self) -> str:
        """I'm free: a busy of yours (or of a call) is over. The light goes dark, or soft green with that option."""
        self._need_light()
        with self._lock:
            self.said, self._until, self._ended = "free", None, ""
            self._free_for_call = self.on_call and self.call_option()
            self._look(force=True)
            if self.said == "free" and self.on_call and self.call_option():
                self._free_for_call = True      # (a call that began since the last look is the one you said it for)
            text = self.line()
        return text

    def toggle(self) -> str:
        """The hotkey and the phone's button: busy when it isn't, free when it is."""
        with self._lock:
            return self.free() if self.state()[0] == "busy" else self.busy()

    # ---- what is true now -----------------------------------------------------------------

    def state(self) -> tuple[str, str]:
        """(what you are, where it comes from): ("busy", "you"), ("busy", "call"), ("free", "you") or ("", "")."""
        if self.said == "busy":
            return "busy", "you"
        if self.said == "free":
            return "free", "you"
        if self.on_call and self.call_option():
            return "busy", "call"
        return "", ""

    def signal(self) -> bool:
        """Are you busy now (said by you or because of a call)? What a listener may tell."""
        return self.state()[0] == "busy"

    def _kind(self) -> str:
        """What the light shows: free only shows when that option is on."""
        kind = self.state()[0]
        return "" if kind == "free" and not self.free_option() else kind

    def line(self) -> str:
        """In words: "Busy until 15:30", "Busy", "Busy: on a call", "Free" ("" when nothing is said)."""
        kind, source = self.state()
        if kind == "free":
            return "Free"
        if kind == "busy":
            if source == "call":
                return "Busy: on a call"
            until = self._until            # (read once: the tray asks without our lock while the watcher may end the time)
            return f"Busy until {clock_text(until[1])}" if until else "Busy"
        return ""

    # ---- the look -------------------------------------------------------------------------

    def poll(self, force: bool = False) -> None:
        """The clock and the calls; show the change, if there is one."""
        with self._lock:
            if self._stop.is_set() or not self.wanted():
                self._reset()
                return
            self._look(force)

    def _look(self, force: bool = False) -> None:
        now, wall = self._clock(), self._wall()
        if self.said == "busy" and self._until is not None and (now >= self._until[0] or wall >= self._until[1]):
            self.said, self._until, self._ended = "", None, "timer"      # (the time is up: you haven't said anything since)
        if self.call_option():
            if force or now - self._call_at >= CALL_POLL:
                self._call_at = now
                try:
                    call = bool(self._in_call())
                except Exception:
                    call = False
                if self.on_call and not call:
                    if self.said == "free" and self._free_for_call:
                        self.said = ""                      # (the call you said you were free for is over)
                    if self.said == "":
                        self._ended = "call"
                self.on_call = call
        elif self.on_call:
            self.on_call = False
        if self.said != "free":
            self._free_for_call = False
        self._settle()

    def _reset(self) -> None:
        self.said, self._until, self.on_call, self._free_for_call, self._ended = "", None, False, False, ""
        self._call_at = -1e9
        self._settle()

    def _settle(self) -> None:
        """Make the light match what is said: red or green, or its own look."""
        m = self.m
        kind = self._kind()
        target = self.light_id() if kind and not self._stop.is_set() else ""
        blind = signals.active(m)
        was = self.lit
        self.lit = kind
        if self.painted and self.painted != target:
            old, self.painted, self.shown = self.painted, None, ""      # (let go first: what comes next is asked of netwatch.effective)
            self._send(old, None)
        if target:
            if self.painted == target:
                if self.shown != kind or blind != self._blind:
                    self.shown = kind
                    self._send(target, kind)
            elif not m.is_locked(target) and self._send(target, kind):
                self.painted, self.shown = target, kind
        self._blind = blind
        self._tell(was)
        keys = getattr(m, "signalkeys", None)
        if keys is not None:
            keys.refresh()          # (and the key that shows it: signalkeys.py)
        now_told = (self.signal(), self.wanted())
        if now_told != self._announced:
            self._announced = now_told
            signals.announce(m)     # (Home Assistant hears it through the manager: this module knows nothing of it)

    def _tell(self, was: str) -> None:
        """"Why did my lights change?" hears what is said ("Busy until 15:30") and when it ends, as a signal with no Undo
        step, not at every look. Nothing when no light shows it."""
        m = self.m
        if self._stop.is_set():
            self._told = ""                         # (the app is ending: nobody needs to read that)
            return
        if self.lit:
            line = self.line()
            if self.painted and line != self._told:
                self._told = line
                m.note(line, "Busy", [self.painted], "signal")
        elif self._told:
            ids = [self.light_id()] if self.light_id() else []
            if self.said == "free":
                end = "Free"
            elif self._ended == "call":
                end = "Call is over: no longer busy"
            else:
                end = "No longer busy"
            self._told = ""
            m.note(end, "Busy", ids, "signal")

    def _held(self, st, kind: str):
        """The state the light shows while it shows this: a plain, steady color of its own."""
        own = st.brightness if st.on else 100
        level = max(BUSY_LEAST, own) if kind == "busy" else max(FREE_LEAST, min(own, FREE_MOST))
        return st.patched({"on": True, "mode": "color", "color": rgb_to_hex(self.color(kind)), "pulse": 0, "brightness": level})

    def _send(self, dev_id: str, kind: str | None) -> bool:
        """The color of `kind` on the light (a plain one), or with None its real state again."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            if worker is None or st is None:
                return False
            if dev_id == m.micmute.painted:
                return True                         # (the mute is red on this light: it keeps it, and gives back what's right itself)
            if kind is None and getattr(m, "lights_off_for_shutdown", False):
                return True                         # (Windows is shutting down and the PC's lights were switched off for it: their own look sent back now would light them again)
            if dev_id not in getattr(m, "_white", {}):      # (its Balance window is open: the color comes when it closes)
                net = getattr(m, "netwatch", None)          # (its own state again, or the warning when this light shows "no internet")
                back = net.effective(dev_id, st) if net is not None else st
                worker.submit(back if kind is None else self._held(st, kind), instant=True)
        return True

    def effective(self, dev_id: str, st):
        """What this light shows now: the busy color while it is the light that shows it, else what the next holder of a
        light makes of it (netwatch.py, which asks rainwatch.py ...). The key overlays send a light "its state again" when
        their keys change, and the night limit sends it again under a new ceiling: for this light that has to be the
        color (micmute.effective asks this)."""
        if st is not None and dev_id == self.painted and self.shown and dev_id != self.m.micmute.painted:
            return self._held(st, self.shown)
        net = getattr(self.m, "netwatch", None)
        if net is not None:
            return net.effective(dev_id, st)
        attention = getattr(self.m, "attention", None)
        return attention.effective(dev_id, st) if attention is not None else st

    def repaint(self, dev_id: str) -> None:
        """The light that shows it came back (it was off line) and got its state: the color again, over it.
        Takes no lock of ours: the manager calls it with its own lock held."""
        if dev_id == self.painted and self.shown:
            self._send(dev_id, self.shown)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        with self._lock:
            kind, source = self.state() if self.wanted() else ("", "")
            until = self._until[1] if kind == "busy" and source == "you" and self._until else 0
            return {"on": self.wanted(), "light": self.light_id(), "state": kind, "source": source, "until": until,
                    "text": self.line() if kind else "", "shown": bool(self.painted),
                    "call": self.call_option(), "free": self.free_option(), "choices": list(CHOICES)}

    def summary(self) -> str:
        if not self.wanted():
            return "off"
        kind, source = self.state()
        return (f"on (light {self.light_id()}" if self.light_id() else "on (a key of the keyboard") + (f"; {kind}" + (f" ({source})" if source else "") if kind else "") \
            + ("; call option" if self.call_option() else "") + ("; shown" if self.painted else "") + ")"
