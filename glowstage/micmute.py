"""Mute the microphone with one key, and see it in the lights (Setup → Keyboard: Change keys, and Microphone muted).

The hotkey "Mute microphone" (hotkeys.py, no key until you choose one) mutes or unmutes the PC's
microphone for every program at once: the Windows mute of the default recording device. When the
default for calls is another microphone, that one is muted too, so a call app can't pick up the
sound the other way.

While the microphone is muted the lights can show it (all off until you switch them on):
  - one key of a per-key keyboard turns red, on top of any look, the way lockkeys.py lights Caps Lock
    (the same keyboards: MCHOSE GX87, Razer, OpenRGB keyboards that name their keys);
  - and/or one light you pick shows red, and goes back to its own look when the mute is lifted;
  - "red" is orange with "Color-blind friendly signals" on (signals.py), unless you picked a color
    yourself, which is always kept. Switching the setting recolors a mute that is showing at the next look.
  - "Why did my lights change?" hears about it twice, as a signal with no Undo step: when the mute starts
    to show ("Microphone is muted: showing it on Desk strip") and when it stops. Not at every look.
  - "Only during a call": only while a program uses the microphone (calls.py).

Windows is asked, twice a second, by a small thread that only runs while one of those is on. A
missing microphone or anything that goes wrong in Windows means "not muted": nothing to show,
nothing in the log. The mute itself is only ever set by the hotkey.

Core Audio is spoken to through ctypes (no extra packages): IMMDeviceEnumerator finds the default
recording device, its IAudioEndpointVolume has GetMute and SetMute. Everything that touches Windows
sits in `Endpoints`; tests give `Microphone` a stand-in with the same three methods.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import threading
import time
from ctypes import wintypes as wt

from . import calls, signals
from .colors import RGB, hex_to_rgb, scale
from .lockkeys import clean_color, find_leds

log = logging.getLogger(__name__)

POLL = 0.4              # seconds between two looks at the mute
CALL_POLL = 2.0         # ... and at which programs use the microphone (that one reads the registry)
RED: RGB = (255, 0, 0)
CONSOLE, COMMUNICATIONS = 0, 2          # eConsole, eCommunications
RENDER, CAPTURE = 0, 1                  # eRender (what the PC plays: volume.py), eCapture

# key -> (name in the window, virtual key, OpenRGB names, Razer grid spot (row, column))
KEYS = {
    "scroll": ("Scroll Lock", 0x91, ("Scroll Lock",), (0, 16)),
    "pause": ("Pause", 0x13, ("Pause/Break", "Pause"), (0, 17)),
    "esc": ("Esc", 0x1B, ("Escape", "Esc"), (0, 1)),
    "caps": ("Caps Lock", 0x14, ("Caps Lock",), (3, 1)),
    "num": ("Num Lock", 0x90, ("Num Lock",), (1, 18)),
}
LABELS = {k: v[0] for k, v in KEYS.items()}
VKS = {k: v[1] for k, v in KEYS.items()}
NAMES = {k: v[2] for k, v in KEYS.items()}
SPOTS = {k: v[3] for k, v in KEYS.items()}


def clean_key(value) -> str:
    """"" (no key) or one of the keys above."""
    value = str(value or "").strip()
    if value and value not in KEYS:
        raise ValueError("Choose a key from the list")
    return value


def clean_light(value) -> str:
    """"" (no light) or a light's id."""
    return str(value or "").strip()[:200]


def key_leds(dev) -> dict[str, int]:
    """Which pixel of this light is each key it can show the mute on: {"scroll": 53, ...}."""
    return find_leds(dev, VKS, NAMES, SPOTS)


# ---- Windows ---------------------------------------------------------------------------------

HRESULT = ctypes.c_long
CLSCTX_ALL = 23
COINIT_MULTITHREADED = 0
RPC_E_CHANGED_MODE = -2147417850        # 0x80010106: this thread already has a COM apartment


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    out = _GUID()
    if ctypes.WinDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(out)) != 0:
        raise OSError(f"bad GUID {text}")
    return out


def _method(ptr: int, index: int, *argtypes):
    """Method number `index` in the vtable of the COM object at `ptr`: called with the object first."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    fn = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    proto = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, *argtypes)
    return lambda *args: _check(proto(fn)(ptr, *args))


def _check(hr: int) -> int:
    if hr < 0:
        raise OSError(f"Core Audio answered 0x{hr & 0xFFFFFFFF:08X}")
    return hr


def _release(ptr: int) -> None:
    """IUnknown::Release (method 2)."""
    if ptr:
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        fn = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[2]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(fn)(ptr)


@contextlib.contextmanager
def _com():
    """COM for this thread, for the length of the block."""
    ole = ctypes.WinDLL("ole32")
    ole.CoInitializeEx.restype = HRESULT
    hr = ole.CoInitializeEx(None, COINIT_MULTITHREADED)
    if hr < 0 and hr != RPC_E_CHANGED_MODE:
        raise OSError(f"COM didn't start (0x{hr & 0xFFFFFFFF:08X})")
    try:
        yield
    finally:
        if hr >= 0:
            ole.CoUninitialize()


@contextlib.contextmanager
def _interface(ptr: int):
    try:
        yield ptr
    finally:
        _release(ptr)


class Endpoints:
    """The default recording device of a role, as Windows has it. Each call makes its own COM
    objects and lets them go again, on whatever thread asks; it raises OSError when anything fails.
    (volume.py asks the playback device the same way: FLOW = RENDER.)"""

    FLOW = CAPTURE

    CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
    IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
    IID_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"

    @contextlib.contextmanager
    def _device(self, role: int):
        with _com():
            ole = ctypes.WinDLL("ole32")
            enum = ctypes.c_void_p()
            _check(ole.CoCreateInstance(ctypes.byref(_guid(self.CLSID_ENUMERATOR)), None, CLSCTX_ALL,
                                        ctypes.byref(_guid(self.IID_ENUMERATOR)), ctypes.byref(enum)))
            with _interface(enum.value):
                dev = ctypes.c_void_p()
                _method(enum.value, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                    self.FLOW, role, ctypes.byref(dev))
                with _interface(dev.value):
                    yield dev.value

    @contextlib.contextmanager
    def _volume(self, role: int):
        with self._device(role) as dev:
            vol = ctypes.c_void_p()
            _method(dev, 3, ctypes.POINTER(_GUID), wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(_guid(self.IID_VOLUME)), CLSCTX_ALL, None, ctypes.byref(vol))
            with _interface(vol.value):
                yield vol.value

    def device_id(self, role: int) -> str:
        with self._device(role) as dev:
            text = ctypes.c_void_p()
            _method(dev, 5, ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(text))
            try:
                return ctypes.wstring_at(text.value)
            finally:
                ctypes.WinDLL("ole32").CoTaskMemFree(ctypes.c_void_p(text.value))

    def get_mute(self, role: int) -> bool:
        with self._volume(role) as vol:
            muted = wt.BOOL()
            _method(vol, 15, ctypes.POINTER(wt.BOOL))(ctypes.byref(muted))
            return bool(muted.value)

    def set_mute(self, role: int, muted: bool) -> None:
        with self._volume(role) as vol:
            _method(vol, 14, wt.BOOL, ctypes.c_void_p)(wt.BOOL(bool(muted)), None)


class Microphone:
    """The PC's microphone, muted for every program. `endpoints` is Endpoints (a fake in tests)."""

    def __init__(self, endpoints=None):
        self.ep = endpoints or Endpoints()
        self._failing = False           # (the first failure is logged, not every one after it)

    def _ok(self, fn, default):
        try:
            out = fn()
            self._failing = False
            return out
        except Exception as e:
            if not self._failing:
                log.debug("Microphone mute: %s", e)
            self._failing = True
            return default

    def muted(self) -> bool:
        """Is the default microphone muted? No microphone, or no answer: no."""
        return self._ok(lambda: self.ep.get_mute(CONSOLE), False)

    def _roles(self) -> list[int]:
        """The default microphone, and the default one for calls when that is another."""
        roles = [CONSOLE]
        try:
            if self.ep.device_id(COMMUNICATIONS) != self.ep.device_id(CONSOLE):
                roles.append(COMMUNICATIONS)
        except Exception:
            pass                        # (no separate one: just the first)
        return roles

    def set_muted(self, muted: bool) -> bool:
        """Mute or unmute the default microphone(s). Whether the first one took it."""
        def run() -> bool:
            roles = self._roles()
            done = False
            for role in roles:
                try:
                    self.ep.set_mute(role, muted)
                    done = done or role == CONSOLE
                except Exception as e:
                    if role == CONSOLE:
                        raise
                    log.debug("Microphone mute (calls): %s", e)
            return done
        return self._ok(run, False)

    def toggle(self) -> bool | None:
        """The hotkey: mute, or unmute when it is muted. The new state; None when it didn't work."""
        target = not self.muted()
        return target if self.set_muted(target) else None


# ---- the lights ------------------------------------------------------------------------------

class MicMute:
    def __init__(self, manager, microphone=None, in_call=None):
        self.m = manager
        self.mic = microphone or Microphone()
        self._in_call = in_call or (lambda: "microphone" in calls.in_use())
        self.lit = False                   # the mute is to be shown now
        self.muted = False                 # ... the microphone is muted now (shown or not)
        self.painted: str | None = None   # the light that shows it now (its id)
        self._told: list[str] = []         # the lights "Why did my lights change?" was told show it (the end is told too)
        self._blind = False                # the "Color-blind friendly signals" setting as the last look found it
        self._call = (-1e9, False)         # when the programs were asked last, and the answer
        self._known: dict[str, tuple] = {}       # light id -> (what it was made of, its keys)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def key(self) -> str:
        try:
            return clean_key(self.settings.get("mic_mute_key"))
        except ValueError:
            return ""

    def light_id(self) -> str:
        light = clean_light(self.settings.get("mic_mute_light"))
        return light if light in self.m.devices else ""

    def call_only(self) -> bool:
        return bool(self.settings.get("mic_mute_call"))

    def color(self) -> RGB:
        try:
            value = clean_color(self.settings.get("mic_mute_color"))
        except ValueError:
            value = ""
        return hex_to_rgb(value) if value else signals.rgb("stop", self.m)    # (red, or orange with "Color-blind friendly signals")

    # ---- which keys -----------------------------------------------------------------------

    def keyboards(self, online: bool = True) -> list:
        """The lights that have the chosen key."""
        key = self.key()
        if not key:
            return []
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and key in self._leds(d)]

    def _leds(self, dev) -> dict[str, int]:
        """key_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, key_leds(dev))
        return hit[1]

    def capable(self) -> list:
        """The lights that have at least one of the keys, whichever is chosen."""
        return [d for d in list(self.m.devices.values()) if d.online and self._leds(d)]

    def wanted(self) -> bool:
        return bool(self.keyboards() or self.light_id())

    # ---- what a frame gets ----------------------------------------------------------------

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The pixel of this light to turn red while the mute is shown, at this brightness (percent)."""
        if not self.lit:
            return None
        at = self._leds(dev).get(self.key())
        return None if at is None else {at: scale(self.color(), level / 100)}

    # ---- the thread -----------------------------------------------------------------------

    def sync(self) -> None:
        """Start the watcher when it's wanted, and let go of the lights when it isn't. Cheap: called
        whenever the lights or the settings change."""
        if self._stop.is_set():
            return
        if self.wanted():
            with self._guard:
                if self._thread is None or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._run, name="micmute", daemon=True)
                    self._thread.start()
        elif self.lit or self.painted:
            self._show(False)

    def changed(self) -> None:
        """A setting changed: look at once, and show it."""
        self.sync()
        if self.wanted():
            self.poll(force=True)
        elif self.lit or self.painted:
            self._show(False)

    def stop(self) -> None:
        self._stop.set()
        if self.painted:
            self._paint_light(False)

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.wanted():
                with self._guard:
                    if not self.wanted():
                        self._thread = None
                        break
                continue
            try:
                self.poll()
            except Exception:
                log.exception("mute display: reading the microphone failed")
            self._stop.wait(POLL)
        if self.lit or self.painted:
            self._show(False)

    def in_call(self, fresh: bool = False) -> bool:
        """Does a program use the microphone? Asked at most every CALL_POLL seconds, unless `fresh`."""
        now = time.monotonic()
        if fresh or now - self._call[0] >= CALL_POLL:
            try:
                self._call = (now, bool(self._in_call()))
            except Exception:
                self._call = (now, False)
        return self._call[1]

    def poll(self, force: bool = False) -> None:
        """Ask Windows; show the change, if there is one."""
        muted = self.mic.muted()
        if muted != self.muted:
            self.muted = muted
            signals.announce(self.m)        # (Home Assistant hears it through the manager)
        lit = self.muted and (not self.call_only() or self.in_call(fresh=force))
        blind = signals.active(self.m)
        if blind != self._blind:            # the setting was switched: what shows the mute takes the other color
            self._blind = blind
            if lit and lit == self.lit and not force:
                self.reapply()
                if self.painted:
                    self._send(self.painted, self.color())
        if lit != self.lit or force:
            self._show(lit)

    def pressed(self) -> bool | None:
        """The hotkey: toggle the mute, and show it at once (not at the next look). The new state."""
        state = self.mic.toggle()
        if state is not None and self.wanted():
            self.poll(force=True)
        return state

    # ---- showing it -----------------------------------------------------------------------

    def _show(self, lit: bool) -> None:
        was, self.lit = self.lit, lit
        self.reapply()
        self._paint_light(lit)
        if lit != was:
            self._tell(lit)

    def _tell(self, lit: bool) -> None:
        """"Why did my lights change?" hears when the mute starts to show and when it stops (a signal, no Undo
        step), not at every look. Nothing when no light or key shows it."""
        m = self.m
        if lit:
            ids = ([self.painted] if self.painted else []) + [d.id for d in self.keyboards()]
            if not ids:
                return
            self._told = list(dict.fromkeys(ids))
            names = [m.devices[i].name for i in self._told if i in m.devices]
            m.note("Microphone is muted: showing it on " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]),
                   "Mute", self._told, "signal")
        elif self._told:
            m.note("Microphone is unmuted" if not self.muted else "No longer showing the muted microphone", "Mute", self._told, "signal")
            self._told = []

    def reapply(self) -> None:
        """Keyboards that show a plain color aren't redrawn by themselves: send them their color
        again (effects are drawn every frame anyway). Not the ones Glowstage hasn't driven this
        session, or that run the keyboard's own lighting: they aren't ours to draw on."""
        m = self.m
        with m.lock:
            for dev in self.capable():     # (all that have a key: the one chosen before may have to go)
                st = self.effective(dev.id, m.states.get(dev.id))
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and dev.id in m._applied:
                    worker.submit(st, instant=True)

    def _paint_light(self, lit: bool) -> None:
        """The chosen light shows the color for as long as the mute is shown, then its own state
        again. (Only its worker is told; nothing is saved. A change made meanwhile is its real state.)"""
        m = self.m
        target = self.light_id() if lit else ""
        if self.painted and self.painted != target:
            old, self.painted = self.painted, None      # (let go first: what comes next is asked of busy.effective)
            self._send(old, None)
        if target and target != self.painted and not m.is_locked(target) and self._send(target, self.color()):
            self.painted = target

    def _send(self, dev_id: str, color: RGB | None) -> bool:
        """The color on the light (a plain color), or with None its real state again."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
        if worker is None or st is None:
            return False
        if dev_id not in getattr(m, "_white", {}):      # (its Balance window is open: the red comes when it closes)
            busy = getattr(m, "busy", None)             # (its own state again, or the next holder's: busy, then "no internet" ...)
            back = busy.effective(dev_id, st) if busy is not None else st
            worker.submit(back if color is None else self._red(st, color), instant=True)
        return True

    def _red(self, st, color: RGB):
        """The state the light shows while it shows the mute: a plain color of its own, at its brightness."""
        hex_color = "#%02x%02x%02x" % tuple(color)
        return st.patched({"on": True, "mode": "color", "color": hex_color, "brightness": st.brightness if st.on else 100})

    def effective(self, dev_id: str, st):
        """What this light shows now: the red of the mute while it is the light that shows it, else its own
        state. The other key overlays send a light "its state again" when their keys change; for this light
        that has to be the red one, or the first Caps Lock would give it its own look back. A light whose
        Balance window shows a white or a test color keeps that: it's what you are looking at."""
        white = getattr(self.m, "_white", {}).get(dev_id)
        if white is not None:
            return white
        if st is not None and dev_id == self.painted:
            return self._red(st, self.color())
        busy = getattr(self.m, "busy", None)                # (the next in line: busy.py, which asks netwatch.py, rainwatch.py ... after it)
        if busy is not None:
            return busy.effective(dev_id, st)
        attention = getattr(self.m, "attention", None)      # (a light that glows for a program keeps the glow the same way)
        return attention.effective(dev_id, st) if attention is not None else st

    def repaint(self, dev_id: str) -> None:
        """The light that shows the mute came back (it was off line): red again, over the state it got."""
        if dev_id == self.painted:
            self._send(dev_id, self.color())

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        boards = [{"id": d.id, "name": d.name, "keys": [LABELS[k] for k in KEYS if k in self._leds(d)]}
                  for d in list(self.m.devices.values()) if any(k in self._leds(d) for k in KEYS)]
        return {"key": self.key(), "light": self.light_id(), "call": self.call_only(),
                "color": self.settings.get("mic_mute_color") or "",
                "keys": [{"id": k, "label": v} for k, v in LABELS.items()],
                "keyboards": boards, "muted": self.muted, "shown": self.lit}

    def summary(self) -> str:
        if not (self.key() or self.light_id()):
            return "off"
        parts = [f"key {LABELS[self.key()]}" if self.key() else "", f"light {self.light_id()}" if self.light_id() else "",
                 "only during a call" if self.call_only() else ""]
        return "on (" + ", ".join(p for p in parts if p) + ("; muted" if self.muted else "") + ")"
