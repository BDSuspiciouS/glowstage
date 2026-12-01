"""On battery: go easy on the PC's lights (Setup → Automatic; off until you switch it on). For a laptop: a keyboard
and a lightbar use power, so while the charger is out the PC's own lights dim to 50, 30 or 10% (or go off), and
moving looks hold still as their plain color; when the charger goes back in, everything is exactly as it was.
Optionally one PC light also turns a dim amber when the battery is low (below 10, 15 or 20%).

  - Only the PC's lights ("pc" group: the keyboard, OpenRGB, SteelSeries, Razer). A light in the room has its own
    power and is never touched. A light you leave alone, and the one OK to wake holds, are left as they are.
  - A desktop PC has no battery: the setting isn't shown at all, and nothing here ever does anything.
  - Windows says how it is powered (GetSystemPowerStatus: on battery or on the charger, and the percentage). It is
    asked every 12 seconds (every 5 minutes when the PC has no battery) and straight away when Windows says the power
    changed (the charger goes in or out: winutil.watch_windows tells us). No per-frame work, nothing is sent anywhere.
    Windows may say "I don't know" (no percentage, or a charger state it can't tell): then nothing is dimmed, because
    a PC that can't say it is on battery is treated as plugged in. Everything that touches Windows sits in
    `read_power`; tests give `BatteryEase` a stand-in for it.

How it dims: a ceiling per light, the way the night limit and Dim when you're idle work (night.py, idledim.py):
each PC light gets `cap` (devices/base.py), which Device.apply, the glide into a new color (manager.DeviceWorker)
and the effects (engine.py) keep to, and manager.cap_for takes the lowest of all the ceilings. The saved states and
the states in memory are never touched, so a dim can't become the new brightness: not after a restart, not in a
preset you save, and there is nothing for Undo to undo. Off is the same ceiling at nothing: Device.apply treats a
ceiling of 0 as "switched off" and uses the light's own way of going off, which is cleaner than the "away" way
(away.py) because that one changes the lights' states in memory and has to put each one back by hand; a ceiling has
nothing to put back. A dim is a ceiling, not a fraction (like the night limit): a light set lower than 30% keeps
its own brightness, and at night the lowest of the night limit, the idle dim and this one wins.

How it pauses moving looks: the same way, with `plain_only` on the light (devices/base.py). Device.apply, the
worker and the effects engine show a state that moves (an effect, a light's own effect or a color that pulses with
the music) as its plain color (LightState.plain), and the engine draws nothing on such a light (manager.stream_targets).
The saved look is still the effect: when the charger is back it moves again, from the same state.

Signals that keep their color: the light that shows the muted microphone, busy, no internet or rain on the way keeps its
brightness while it shows it (the ceiling is lifted from it until it lets go: asked again as soon as one of them tells
the log, and at every look). The same goes for the low-battery light itself.

The low-battery light follows netwatch.py's rules, and is the last of the overlays on a light (after the muted
microphone, busy, no internet and rain on the way, which keep a light they share; this one stays "painted" behind them and
is shown the moment the one in front lets go: the manager's effective() chain asks micmute, busy, netwatch, rainwatch and
then this): a dim amber of its own, never above 30% of the light, and never above the light's own brightness. Which light:
the one you picked, else the first PC light. A light that is off stays off, and one that is off line waits. A change
made to the light meanwhile is its real state and shows at once: the amber lets go and doesn't come back until the next
time the battery gets low. The warning is its own choice (it works with the dimming off).

"Why did my lights change?": signals with no Undo step: "On battery: the PC's lights dimmed to 30%" (or "... are off",
and "and moving looks paused" when those pause too), "Charging: the PC's lights are back", "Battery is low: showing
it on <light>" and "Battery warning is over".

It can't get stuck: switching it off, the app stopping, Windows no longer being able to tell and the charger coming
back all give the lights back at once.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from typing import NamedTuple

from . import signals
from .colors import RGB, rgb_to_hex
from .idledim import _int
from .netwatch import DIM, DIM_LEAST, clean_light

log = logging.getLogger(__name__)

LEVELS = (0, 10, 30, 50)        # percent the PC's lights dim to on battery, as offered (0: off)
DEFAULT_LEVEL = 30
WARN_AT = (10, 15, 20)          # "the battery is low" below this percent, as offered (0: no warning)
KEYS = ("battery_ease", "battery_level", "battery_pause", "battery_low", "battery_low_light")

POLL = 12.0             # seconds between two looks at the power
POLL_NONE = 300.0       # ... on a PC that has no battery (nothing to watch: it only checks now and then)
RECHECK = 1.5           # seconds after a signal began or ended that the exemptions are looked at again

# GetSystemPowerStatus (winbase.h)
AC_OFFLINE = 0
BATTERY_NONE = 128      # BatteryFlag: no system battery
UNKNOWN = 255           # ... and what a byte says when Windows doesn't know


class Power(NamedTuple):
    battery: bool           # this PC has a battery
    plugged: bool           # it runs on the charger (or Windows can't tell: that counts as plugged in)
    percent: int | None     # how full it is, None when Windows doesn't say

    @property
    def on_battery(self) -> bool:
        return self.battery and not self.plugged


def parse_power(ac: int, flag: int, percent: int) -> Power:
    """What the three bytes of SYSTEM_POWER_STATUS say. BatteryFlag 128 is no battery (255 is "unknown": no battery
    to go by); ACLineStatus 0 is the charger out, 1 in, 255 unknown (plugged in, so nothing is dimmed on a guess);
    BatteryLifePercent 255 is unknown."""
    battery = not (flag & BATTERY_NONE)
    return Power(battery, plugged=ac != AC_OFFLINE, percent=percent if 0 <= percent <= 100 else None)


def read_power() -> Power:
    """Windows' power status right now. Read only. Raises OSError when Windows won't say (or this isn't Windows)."""
    try:
        from ctypes import wintypes as wt

        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                        ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(SYSTEM_POWER_STATUS)]
        kernel32.GetSystemPowerStatus.restype = wt.BOOL
        status = SYSTEM_POWER_STATUS()
        if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            raise OSError("Windows would not say how the PC is powered")
        return parse_power(status.ACLineStatus, status.BatteryFlag, status.BatteryLifePercent)
    except OSError:
        raise
    except Exception as e:                  # (not Windows, no ctypes.WinDLL ...)
        raise OSError(str(e)) from e


def clean_level(value) -> int:
    n = _int(value)
    return n if n in LEVELS else DEFAULT_LEVEL


def clean_low(value) -> int:
    n = _int(value)
    return n if n in WARN_AT else 0


def check(key: str, value):
    """A value from the window for one of the settings (the light is checked by the api: it knows the lights), checked:
    what is saved. ValueError when it isn't one offered."""
    if key in ("battery_ease", "battery_pause"):
        return bool(value)
    if key == "battery_level":
        n = _int(value)
        if n not in LEVELS:
            raise ValueError("Choose one of the levels offered")
        return n
    if key == "battery_low":
        if value in (None, "", False, 0, "0"):
            return 0
        n = _int(value)
        if n not in WARN_AT:
            raise ValueError("Choose one of the percentages offered")
        return n
    return clean_light(value)


def describe_power(p: Power | None) -> str:
    """"On battery: 64%", "Plugged in: 64%" (nothing, for a PC without a battery)."""
    if p is None or not p.battery:
        return ""
    pct = f": {p.percent}%" if p.percent is not None else ""
    return ("Plugged in" if p.plugged else "On battery") + pct


class BatteryEase:
    def __init__(self, manager, power=None, threaded: bool = True):
        self.m = manager
        self._read = power or read_power
        self._threaded = threaded
        self.power: Power | None = None     # what Windows said last (None: not asked yet, or it wouldn't say)
        self.applied: int | None = None     # the ceiling the PC's lights have now (None: none; 0: off)
        self.plain = False                  # moving looks are paused now
        self.painted: str | None = None     # the light that shows the low battery now (its id)
        self._seen = None                   # the state that light had when we took it
        self._yielded = False               # the light was changed meanwhile: not taken back until the battery isn't low any more
        self._yielded_on = ""
        self._said = False                  # "Battery is low" is in the log
        self._told: list[str] = []          # the lights "Why did my lights change?" was told are dimmed (the end is told too)
        self._told_low: list[str] = []      # the light it was told shows the low battery
        self._exempt: frozenset = frozenset()   # the lights that keep their brightness for a signal they show, as of the last look
        self._recheck = 0.0                 # when to look at the exemptions again (time.monotonic), 0: not needed
        self._cant_said = False
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return self.settings.get("battery_ease") is True

    def level(self) -> int:
        return clean_level(self.settings.get("battery_level"))

    def pausing(self) -> bool:
        """Moving looks pause on battery too (on, unless you switched it off)."""
        return self.settings.get("battery_pause") is not False

    def low_at(self) -> int:
        return clean_low(self.settings.get("battery_low"))

    def light_id(self) -> str:
        """The light that warns: the one you picked, else the first PC light that is yours to change."""
        m = self.m
        light = clean_light(self.settings.get("battery_low_light"))
        if light and light in m.devices:
            return light
        for i in m.visible_ids():
            if m.devices[i].group == "pc" and i not in m.left_alone_ids():
                return i
        return ""

    @staticmethod
    def _signal_of(p: Power | None) -> tuple:
        return (bool(p and p.battery), bool(p and p.plugged), p.percent if p else None)

    def signal(self) -> dict | None:
        """What a listener may tell: None on a PC without a battery (or before Windows has said), else whether it runs
        on the charger, how full it is (None when Windows does not say) and whether that is below the low-battery level."""
        p = self.power
        if p is None or not p.battery:
            return None
        return {"plugged": p.plugged, "percent": p.percent, "low": self._low_now()}

    def present(self) -> bool:
        """This PC has a battery (as far as Windows said)."""
        return bool(self.power and self.power.battery)

    def on_battery(self) -> bool:
        return bool(self.power and self.power.on_battery)

    def color(self) -> RGB:
        return signals.rgb("battery", self.m)

    # ---- what the lights get -----------------------------------------------------------------------

    def _wanted(self) -> tuple[int | None, bool]:
        """(the ceiling, moving looks pause) for the power as it is now."""
        if not self.enabled() or not self.on_battery():
            return None, False
        return self.level(), self.pausing()

    def _exempt_ids(self) -> set[str]:
        """The lights that keep their own brightness: they show the muted microphone, busy, no internet, rain or the low battery
        (or a program's pulse or glow, or are flashing for Find a light, or show a white or test color while their Balance
        window is open), and so a ceiling would hide what they say."""
        m = self.m
        out = {m.micmute.painted, m.busy.painted, m.netwatch.painted, m.rainwatch.painted, m.airwatch.painted, self.painted}
        out |= set(m.attention.painted) | set(m._identifying) | set(getattr(m, "_white", {}))
        out.discard(None)
        return out

    def cap_for(self, dev_id: str) -> int | None:
        """The ceiling for one light from this (None: none): only the PC's lights, never one you leave alone or one that
        shows a signal. Asked with the manager's lock held or not."""
        top = self.applied
        if top is None:
            return None
        m = self.m
        with m.lock:
            dev = m.devices.get(dev_id)
            if dev is None or dev.group != "pc" or dev_id in m.left_alone_ids() or dev_id in self._exempt_ids():
                return None
            return top

    def plain_for(self, dev_id: str) -> bool:
        """Does this light show moving looks as their plain color now?"""
        if not self.plain:
            return False
        m = self.m
        with m.lock:
            dev = m.devices.get(dev_id)
            return dev is not None and dev.group == "pc" and dev_id not in m.left_alone_ids()

    def fit(self, dev) -> None:
        """A light that just came: the pause of now (its ceiling comes from manager.cap_for)."""
        dev.plain_only = self.plain_for(dev.id)

    def nudge(self) -> None:
        """A signal began or ended (manager.note): look at what keeps its brightness again now and a moment later, when the
        light that let go has really let go. Takes no lock: the caller may hold the manager's."""
        self._recheck = time.monotonic() + RECHECK
        self._wake.set()

    def power_changed(self) -> None:
        """Windows says the power changed (the charger went in or out): look now. Runs on Windows' message thread, so it
        only wakes the thread that looks."""
        self._wake.set()

    def _fit_lights(self, quiet: bool = False) -> list[str]:
        """Give every light the ceiling and the pause of now and send the ones that changed their look again (they glide
        where they can). The ids of the lights that are on and changed."""
        m = self.m
        with m.lock:
            changed = []
            for dev in m.devices.values():
                old = (dev.cap, dev.plain_only)
                dev.cap, dev.plain_only = m.cap_for(dev.id), self.plain_for(dev.id)
                if (dev.cap, dev.plain_only) != old:
                    changed.append(dev.id)
            self._exempt = frozenset(self._exempt_ids())
            again = [(m.workers[i], m.micmute.effective(i, m.states[i])) for i in changed
                     if i in m.states and i in m.workers and m.states[i].on and m.devices[i].online]
        for worker, state in again:
            worker.submit(state)
        return [i for i in changed if m.states.get(i) is not None and m.states[i].on]

    def _apply(self, top: int | None, plain: bool) -> None:
        """The ceiling or the pause changed (or the settings did): give them to the lights and tell the log."""
        was = (self.applied, self.plain)
        self.applied, self.plain = top, plain
        ids = self._fit_lights()
        log.info("On battery: %s", "the PC's lights are back" if top is None and not plain else
                 "the PC's lights are off" if top == 0 else f"the PC's lights at most {top}%" + (", moving looks paused" if plain else ""))
        m = self.m
        if top is None and not plain:
            if self._told:
                m.note("Charging: the PC's lights are back", "Battery", self._told, kind="signal")
            self._told = []
        elif ids or (self._told and was != (top, plain)):
            if top == 0:
                words = "On battery: the PC's lights are off"
            else:
                words = f"On battery: the PC's lights dimmed to {top}%" + (" and moving looks paused" if plain else "")
            self._told = list(dict.fromkeys(self._told + ids))
            m.note(words, "Battery", self._told, kind="signal")

    # ---- looking -----------------------------------------------------------------------------------

    def check(self) -> bool:
        """Ask Windows how the PC is powered and act on it. True when the lights' ceiling or pause changed."""
        try:
            power = self._read()
            self._cant_said = False
        except Exception as e:
            if not self._cant_said:
                log.info("Can't tell how this PC is powered (%s)", e)
            self._cant_said = True
            power = None            # (no answer: as plugged in, so nothing stays dimmed on a guess)
        return self.settle(power)

    def settle(self, power: Power | None) -> bool:
        """Make the lights match this power status and the settings. True when the ceiling or the pause changed."""
        with self._lock:
            if self._stop.is_set():
                return False
            before = self.power
            self.power = power
            if self._signal_of(power) != self._signal_of(before):
                signals.announce(self.m)            # (Home Assistant hears it through the manager)
            top, plain = self._wanted()
            changed = (top, plain) != (self.applied, self.plain)
            if changed:
                self._apply(top, plain)
            elif self._exempt_ids() != self._exempt:
                self._fit_lights()                  # (a light started or stopped showing a signal: its ceiling is lifted or put back)
            low = self._settle_light()
            keys = getattr(self.m, "signalkeys", None)
            if keys is not None:
                keys.refresh()                      # (and the key that shows it: signalkeys.py)
            if changed or low or self.present() != bool(before and before.battery):
                self.m._changed()
            return changed

    def changed(self) -> None:
        """A setting changed: use it now (what Windows said last, no question to Windows) and look again."""
        with self._lock:
            if self._stop.is_set():
                return
            self.settle(self.power)
        self._wake.set()

    # ---- the low battery's light -----------------------------------------------------------------

    def _low_now(self) -> bool:
        p, at = self.power, self.low_at()
        return bool(at and p and p.on_battery and p.percent is not None and p.percent < at)

    def key_signal(self) -> bool:
        """Is the battery low, for a key to show? (Its own switch is the "low" level; the light isn't needed.)"""
        return self._low_now()

    def _settle_light(self) -> bool:
        """The amber on its light while the battery is low, its own look otherwise. True when something changed."""
        m = self.m
        if self._yielded and self._yielded_on != self.light_id():
            self._yielded = False           # (another light was chosen: that one hasn't been changed by you)
        low = self._low_now()
        if not low:
            self._yielded = False
        target = self.light_id() if low and not self._yielded else ""
        did = False
        if self.painted and self.painted != target:
            self._give_back()
            did = True
        if not low and self._told_low:
            m.note("Battery warning is over", "Battery", self._told_low, kind="signal")
            self._told_low = []
        if not low:
            self._said = False
        if not target:
            return did
        if self.painted == target:
            if m.states.get(target) is not self._seen:      # (changed meanwhile: that is what shows)
                st = m.states.get(target)
                if st is not None and st.on and st.mode == "effect" and st.effect == "music_show":
                    self._seen = st                         # (the light show started: the amber stays on top)
                    self._send(target, self.color())
                else:
                    self.painted, self._yielded, self._yielded_on = None, True, target
                    self._refit(target)
                    return True
            return did
        if self._takeable(target):
            self.painted, self._seen = target, m.states.get(target)
            self._refit(target)                             # (it keeps its own brightness while it warns)
            self._send(target, self.color())
            dev = m.devices.get(target)
            pct = self.power.percent if self.power else None
            log.info("Battery is low (%s%%): showing it on %s", pct, getattr(dev, "name", target))
            self._told_low = [target]
            m.note(f"Battery is low: showing it on {getattr(dev, 'name', target)}", "Battery", [target], kind="signal")
            self._said = True
            return True
        if not self._said:
            log.info("Battery is low (no light can show it right now)")
            self._said = True
        return did

    def _takeable(self, dev_id: str) -> bool:
        """May this light take the amber now: there, on and left to us. (When the mute, busy, no internet or rain has it, this takes
        it all the same and waits behind: sending nothing, but ready the moment the one in front lets go.)"""
        m = self.m
        dev, st = m.devices.get(dev_id), m.states.get(dev_id)
        if dev is None or st is None or not dev.online or not st.on:
            return False
        return dev_id not in m.left_alone_ids() and dev_id not in m._identifying

    def _covered(self, dev_id: str) -> bool:
        """Does something in front of this overlay hold the light (the mute, busy, no internet or rain)?"""
        m = self.m
        return dev_id in (m.micmute.painted, m.busy.painted, m.netwatch.painted, m.rainwatch.painted, m.airwatch.painted)

    def _refit(self, dev_id: str) -> None:
        """The light took or gave up the amber: its ceiling follows."""
        m = self.m
        with m.lock:
            dev = m.devices.get(dev_id)
            if dev is not None:
                dev.cap = m.cap_for(dev_id)
            self._exempt = frozenset(self._exempt_ids())

    def _give_back(self) -> None:
        dev_id, self.painted, self._seen = self.painted, None, None
        if dev_id:
            self._refit(dev_id)
            self._send(dev_id, None)

    def _send(self, dev_id: str, color: RGB | None) -> bool:
        """The color on the light (a plain, dim one), or with None its real state again."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            if worker is None or st is None:
                return False
            if self._covered(dev_id):
                return True                         # (the mute, busy, no internet or rain has the light: it keeps it, and gives back what's right itself)
            if dev_id not in getattr(m, "_white", {}):      # (its Balance window is open: the color comes when it closes)
                worker.submit(st if color is None else self._amber(st, color), instant=True)
        return True

    def _amber(self, st, color: RGB):
        """The state the light shows while it shows this: a plain, dim color of its own."""
        return st.patched({"on": True, "mode": "color", "color": rgb_to_hex(color), "pulse": 0,
                           "brightness": max(DIM_LEAST, min(st.brightness, DIM))})

    def held(self, dev_id: str, st):
        """The amber state when this light is the light that shows it and nothing has changed it, else None.
        (netwatch.py and rainwatch.py ask: when they let go of a shared light it goes to this, not to its own look.)"""
        if st is not None and dev_id == self.painted and st is self._seen:
            return self._amber(st, self.color())
        return None

    def effective(self, dev_id: str, st):
        """What this light shows now: the amber while it is the light that shows it, else what the next holder of a light
        makes of it (attention.py). The key overlays send a light "its state again" when their keys change, and the night
        limit sends it again under a new ceiling: for this light that has to be the amber."""
        if not self._covered(dev_id):
            amber = self.held(dev_id, st)
            if amber is not None:
                return amber
        attention = getattr(self.m, "attention", None)
        return attention.effective(dev_id, st) if attention is not None else st

    def repaint(self, dev_id: str) -> None:
        """The light that shows it came back (it was off line) and got its state: the amber again, over it.
        Takes no lock of ours: the manager calls it with its own lock held."""
        if dev_id == self.painted:
            self._send(dev_id, self.color())

    # ---- the thread ---------------------------------------------------------------------------------

    def start(self) -> None:
        if not self._threaded or self._stop.is_set():
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="battery", daemon=True)
                self._thread.start()

    def stop(self) -> None:
        """Glowstage is closing: the lights get their own look back (a ceiling lives only in memory)."""
        with self._lock:
            if self._stop.is_set():
                return
            self.applied, self.plain = None, False
            if getattr(self.m, "lights_off_for_shutdown", False):
                # Windows is shutting down and the PC's lights were switched off for it: their looks sent back now
                # would light them again. Nothing is left to give back (the ceiling lives only in memory).
                self.painted, self._seen = None, None
            else:
                self._give_back()
                self._fit_lights()
            self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:
                log.exception("battery: a look failed")
            wait = POLL if self.present() else POLL_NONE
            if self._recheck:
                wait = min(wait, max(0.05, self._recheck - time.monotonic()))
                if self._recheck <= time.monotonic():
                    self._recheck = 0.0
            self._wake.wait(wait)
            self._wake.clear()

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        with self._lock:
            p = self.power
            return {"present": self.present(), "onBattery": self.on_battery(), "percent": p.percent if p else None,
                    "text": describe_power(p), "active": self.applied is not None or self.plain, "shown": bool(self.painted)}

    def summary(self) -> str:
        if not self.present():
            return "no battery"
        parts = [f"on ({'off' if self.level() == 0 else str(self.level()) + '%'}{', pausing looks' if self.pausing() else ''})" if self.enabled() else "off"]
        if self.low_at():
            parts.append(f"warning below {self.low_at()}%" + ("; shown" if self.painted else ""))
        return ", ".join(parts) + ("; on battery" if self.on_battery() else "")
