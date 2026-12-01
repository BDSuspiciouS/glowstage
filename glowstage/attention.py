"""When a program wants your attention, the lights give a soft pulse (Setup → Automatic).

A chat message, a call coming in, a finished download: the program flashes its taskbar button.
Windows tells every program that watches for it (a "shell hook"), so the lights can do the same, in
that program's color, and you notice it from the corner of your eye. Off until you switch it on.

  - Two gentle swells, about a second and a half in all (softer and slower with "Soften flashes"),
    on the lights you pick: all of them, one of your groups, or one light.
  - Optional: after the pulse, one light you pick keeps a dim glow in that color until you bring that
    program to the front, or 10 minutes have passed.
  - A color for every well-known program (Discord, Teams, WhatsApp, ...), one you choose for the rest.
  - Once per program per 20 seconds at most (a window keeps flashing), never for Glowstage itself,
    never on a light you leave alone, never on a light that is off, never while the light show runs
    and, if you like, never while a game is full screen.

How it reaches the lights, the way micmute.py shows the mute on a light: the light's worker is handed a
plain color (the pulse's brightness at that moment) and, when it's over, its real state again. While
a light is ours, manager.stream_targets skips it, so a look that is drawn every frame doesn't draw over
it. Nothing is saved: the look simply continues afterwards. The pulses are no change of look, so they don't
go through the manager's _apply, but each one is told to the list "Why did my lights change?" (manager.note):
one entry per pulse, marked as a pulse, with no Undo step. It can't get stuck:
  - every light we take has a time it must be given back by (the pulse's end; the glow's 10 minutes);
  - the thread gives back what is past that time at every step, and everything when it ends, when the
    switch goes off, when the light show starts and when the app stops;
  - a light whose state you changed meanwhile is simply let go (your change is already showing).
The night limit keeps applying: the plain color goes through the light's own ceiling like any other.

The same pulse can be asked for from outside (notify): `Glowstage.exe --flash "#00e05a" --times 3` or
the link /do/flash/00e05a/3, for a doorbell in Home Assistant or a script that finished. That works
with the switch for programs off too, goes first over a program's pulse, and runs 1 to 5 times.

The logic (who flashed, which color, how often, the curve of the pulse, which lights) is plain
Python without Windows. Everything that touches Windows sits in `ShellHook` and `window_program`;
tests give `Attention` a stand-in for the hook and call `tick` themselves.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import math
import os
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass

from .lockkeys import clean_color
from .quiet import PROGRAM

log = logging.getLogger(__name__)

# ---- the numbers ------------------------------------------------------------------------------

DEFAULT_COLOR = "#ffb000"      # warm amber: any program that has no color of its own
PULSE_SECONDS = 1.5            # two swells in all
SOFT_SECONDS = 2.4             # ... with "Soften flashes": slower
PEAK, SOFT_PEAK = 70, 45       # brightest the pulse gets (percent); never above the light's own setting ...
PEAK_LEAST = 25                # ... except that a dim light still gets at least this much
FLOOR = 4                      # between the swells it is down to this, not off
GLOW_LEVEL = 20                # the dim glow (percent, or the light's own when that is lower)
GLOW_SECONDS = 600.0           # ... for 10 minutes at most
EVERY = 20.0                   # seconds between two pulses for the same program
FAST_STEP = 0.07               # seconds between two colors sent to a light that takes many (local lights)
SLOW_STEP = 0.25               # ... to a light on the network
IDLE = 5.0                     # the thread looks this often when nothing is going on
MAX_ROUNDS = 5                 # a notification (notify) pulses at most this many times in a row

HSHELL_WINDOWACTIVATED = 4
HSHELL_RUDEAPPACTIVATED = 0x8004
HSHELL_FLASH = 0x8006

# label, exe names (lower case), color
PROGRAMS = (
    ("Discord", ("discord.exe", "discordptb.exe", "discordcanary.exe"), "#5865f2"),
    ("Teams", ("ms-teams.exe", "teams.exe"), "#6264a7"),
    ("WhatsApp", ("whatsapp.exe", "whatsapp.root.exe"), "#25d366"),
    ("Slack", ("slack.exe",), "#e01e5a"),
    ("Telegram", ("telegram.exe",), "#2aabee"),
    ("Signal", ("signal.exe",), "#3a76f0"),
    ("Outlook", ("olk.exe", "outlook.exe"), "#0078d4"),
    ("Thunderbird", ("thunderbird.exe",), "#0a84ff"),
    ("Steam", ("steam.exe",), "#66c0f4"),
    ("Zoom", ("zoom.exe",), "#2d8cff"),
)
COLORS = {exe: color for _, exes, color in PROGRAMS for exe in exes}
OWN_EXES = {"glowstage.exe"}


_telling = threading.local()


@contextlib.contextmanager
def telling(why: str, by: str):
    """A pulse asked for inside this block (Attention.notify) is told to "Why did my lights change?" as `why`, done
    by `by` ("Countdown: Tea is done", "Countdown"). Per thread, so it needs no change of notify's own arguments."""
    before = (getattr(_telling, "why", ""), getattr(_telling, "by", ""))
    _telling.why, _telling.by = why, by
    try:
        yield
    finally:
        _telling.why, _telling.by = before


def program_name(exe: str) -> str:
    """What to call a program in words ("Discord"): its label above, or its exe name without ".exe", capitalized."""
    exe = (exe or "").lower()
    for label, exes, _ in PROGRAMS:
        if exe in exes:
            return label
    stem = exe[:-4] if exe.endswith(".exe") else exe
    return stem[:1].upper() + stem[1:] if stem else "A program"


def clean_color_setting(value) -> str:
    """#rrggbb; "" is the default amber."""
    return clean_color(value) or DEFAULT_COLOR


def clean_lights(value, groups: list[str], light_ids) -> str:
    """"" (all lights), "group:<name>" (one of your groups) or "light:<id>" (one light). Raises
    ValueError for a group or light that isn't there."""
    value = str(value or "").strip()
    if not value or value == "all":
        return ""
    if value.startswith("group:"):
        name = next((g for g in groups if g.casefold() == value[6:].strip().casefold()), None)
        if name is None:
            raise ValueError("Choose a group from the list")
        return "group:" + name
    if value.startswith("light:") and value[6:] in light_ids:
        return value
    raise ValueError("Choose a light or group from the list")


def clean_light(value, light_ids) -> str:
    """"" (no light) or the id of a light."""
    value = str(value or "").strip()
    if value and value not in light_ids:
        raise ValueError("Choose a light from the list")
    return value


# ---- the pure part ----------------------------------------------------------------------------

def color_for(exe: str, other: str = DEFAULT_COLOR) -> str:
    """The color of a program's pulse (#rrggbb): its own, or `other` for any other program."""
    exe = (exe or "").lower()
    if exe in COLORS:
        return COLORS[exe]
    if exe.startswith("discord"):
        return COLORS["discord.exe"]
    if exe.startswith("whatsapp"):
        return COLORS["whatsapp.exe"]
    try:
        return clean_color(other) or DEFAULT_COLOR
    except ValueError:
        return DEFAULT_COLOR


def decode(wparam: int, lparam: int) -> tuple[str, int] | None:
    """What a shell hook message says: ("flash", window) or ("front", window); None for the rest."""
    what = int(wparam) & 0xFFFF
    if what == HSHELL_FLASH:
        return "flash", int(lparam)
    if what in (HSHELL_WINDOWACTIVATED, HSHELL_RUDEAPPACTIVATED):
        return "front", int(lparam)
    return None


def duration(soft: bool = False) -> float:
    return SOFT_SECONDS if soft else PULSE_SECONDS


def intensity(t: float, soft: bool = False) -> float:
    """The pulse at `t` seconds after it began, 0 to 1: two swells, each a smooth rise and fall."""
    d = duration(soft)
    if t < 0 or t >= d:
        return 0.0
    phase = t / d * 2.0
    return math.sin(math.pi * (phase - math.floor(phase))) ** 2


def peak(own: int, soft: bool = False) -> int:
    """How bright the swells get on a light that is set to `own` percent."""
    top = SOFT_PEAK if soft else PEAK
    return max(1, min(top, max(PEAK_LEAST, int(own))))


def level(t: float, own: int = 100, soft: bool = False) -> int:
    """The brightness (percent) of the pulse's color `t` seconds in."""
    top = peak(own, soft)
    return max(1, round(FLOOR + (top - FLOOR) * intensity(t, soft)))


def glow_level(own: int) -> int:
    return max(1, min(GLOW_LEVEL, int(own)))


class Gate:
    """Once per program per EVERY seconds: a window that keeps flashing pulses once."""

    def __init__(self, every: float = EVERY):
        self.every = every
        self._last: dict[str, float] = {}

    def allow(self, exe: str, now: float) -> bool:
        last = self._last.get(exe)
        if last is not None and 0 <= now - last < self.every:
            return False
        self._last[exe] = now
        if len(self._last) > 200:       # (a few programs in practice; this only keeps a bad run small)
            self._last = {k: v for k, v in self._last.items() if now - v < self.every}
        return True

    def forget(self) -> None:
        self._last.clear()


@dataclass
class Pulse:
    start: float
    color: str
    soft: bool
    st: object              # the light's state when we took it (a different one later: you changed it)
    own: int
    step: float
    sent: float = -1e9
    rounds: int = 1         # pulses in a row (a notification can ask for more: notify)
    asked: bool = False     # asked for by a command or a link (notify), not by a program's flash


@dataclass
class Glow:
    dev_id: str
    color: str
    exe: str
    hwnd: int
    armed: float            # when the pulse is over and the glow begins
    until: float
    st: object
    painted: bool = False


# ---- Windows ----------------------------------------------------------------------------------

def window_program(hwnd: int) -> tuple[str, int]:
    """(the program's exe name in lower case, its process id) of a window; ("", 0) when unknown.
    Same way automations.py finds the program in front."""
    try:
        from .automations import _process_name
        pid = wt.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        return _process_name(hwnd), pid.value
    except Exception:
        return "", 0


WM_CLOSE, WM_DESTROY = 0x0010, 0x0002
WS_POPUP, WS_EX_TOOLWINDOW = 0x80000000, 0x00000080
_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_CLASS = "GlowstageAttentionHook"
_hooks: dict[int, "ShellHook"] = {}        # window -> its hook (read by the window procedure)
_window_class: dict = {}                    # kept for the whole run: the class and its window procedure
_class_lock = threading.Lock()


def _user32():
    u32 = ctypes.WinDLL("user32")
    u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.DefWindowProcW.restype = ctypes.c_ssize_t
    u32.RegisterClassW.argtypes = [ctypes.c_void_p]
    u32.RegisterClassW.restype = wt.ATOM
    u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u32.CreateWindowExW.restype = wt.HWND
    u32.RegisterShellHookWindow.argtypes = [wt.HWND]
    u32.RegisterShellHookWindow.restype = wt.BOOL
    u32.DeregisterShellHookWindow.argtypes = [wt.HWND]
    u32.DeregisterShellHookWindow.restype = wt.BOOL
    u32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    u32.RegisterWindowMessageW.restype = wt.UINT
    u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.PostMessageW.restype = wt.BOOL
    u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u32.GetMessageW.restype = ctypes.c_int
    u32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    u32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    u32.DispatchMessageW.restype = ctypes.c_ssize_t
    u32.PostQuitMessage.argtypes = [ctypes.c_int]
    return u32


class _WndClass(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", _WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


def _wndproc(hwnd, msg, wparam, lparam):
    hook = _hooks.get(hwnd)
    u32 = _window_class["u32"]
    if hook is not None:
        if hook.message and msg == hook.message:
            try:
                hook.callback(wparam, lparam)
            except Exception:
                log.exception("attention: handling a shell message failed")
            return 0
        if msg == WM_DESTROY:
            u32.DeregisterShellHookWindow(hwnd)
            u32.PostQuitMessage(0)
            return 0
    return u32.DefWindowProcW(hwnd, msg, wparam, lparam)


class ShellHook:
    """A hidden window on its own thread that Windows tells what happens to the taskbar buttons.
    A top-level window (message-only windows don't get shell messages) that is never shown.
    `callback(wparam, lparam)` is called on that thread, so it must be quick."""

    def __init__(self, callback):
        self.callback = callback
        self.message = 0
        self.hwnd = 0
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._ok = False

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and self._ok

    def start(self) -> bool:
        """True when Windows took the hook. False (one line in the log) when it didn't."""
        if self.running():
            return True
        self._ready.clear()
        self._ok = False
        self._thread = threading.Thread(target=self._run, name="attention-hook", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        if not self._ok:
            log.warning("Attention: Windows wouldn't let Glowstage listen for flashing windows")
        return self._ok

    def stop(self) -> None:
        hwnd, thread = self.hwnd, self._thread
        if hwnd:
            try:
                _window_class["u32"].PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(2)
        self._ok = False

    def _run(self) -> None:
        hwnd = 0
        try:
            with _class_lock:
                if "u32" not in _window_class:
                    u32 = _user32()
                    k32 = ctypes.WinDLL("kernel32")
                    k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
                    k32.GetModuleHandleW.restype = wt.HMODULE
                    proc = _WNDPROC(_wndproc)
                    cls = _WndClass(lpfnWndProc=proc, hInstance=k32.GetModuleHandleW(None), lpszClassName=_CLASS)
                    if not u32.RegisterClassW(ctypes.byref(cls)):
                        raise OSError("the window class was refused")
                    _window_class.update(u32=u32, proc=proc, cls=cls)      # (kept: Windows calls proc as long as we run)
            u32, cls = _window_class["u32"], _window_class["cls"]
            self.message = u32.RegisterWindowMessageW("SHELLHOOK")
            hwnd = u32.CreateWindowExW(WS_EX_TOOLWINDOW, _CLASS, "Glowstage attention watcher", WS_POPUP,
                                       0, 0, 0, 0, None, None, cls.hInstance, None)
            if not hwnd:
                raise OSError("the window could not be made")
            _hooks[hwnd] = self
            if not self.message or not u32.RegisterShellHookWindow(hwnd):
                raise OSError("Windows refused the shell hook")
            self.hwnd, self._ok = hwnd, True
            self._ready.set()
            msg = wt.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            log.debug("attention hook: %s", e)
        finally:
            self._ok = False
            self.hwnd = 0
            if hwnd:
                _hooks.pop(hwnd, None)
            self._ready.set()


# ---- the lights -------------------------------------------------------------------------------

class Attention:
    def __init__(self, manager, hook=None, full_screen=None, programs=None, own_pid: int | None = None):
        self.m = manager
        self._hook = hook if hook is not None else ShellHook(self.on_message)
        if hook is not None:
            hook.callback = self.on_message
        self._full_screen = full_screen or _full_screen
        self._programs = programs or window_program
        self._own_pid = os.getpid() if own_pid is None else own_pid
        self.gate = Gate()
        self._pulses: dict[str, Pulse] = {}
        self._glow: Glow | None = None
        self._painted: frozenset = frozenset()     # (read by the engine's thread: kept as one value, no lock)
        self._shown: dict[str, tuple] = {}         # light -> (its state when we took it, the plain color we sent it): see effective()
        self.failed = False                # Windows refused the hook (until the switch is turned again)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("attention"))

    def other_color(self) -> str:
        try:
            return clean_color_setting(self.settings.get("attention_color"))
        except ValueError:
            return DEFAULT_COLOR

    def soft(self) -> bool:
        return bool(self.settings.get("soft_flashes"))

    def glow_wanted(self) -> bool:
        return bool(self.settings.get("attention_glow"))

    def glow_light(self) -> str:
        light = str(self.settings.get("attention_glow_light") or "").strip()
        return light if light in self.m.devices else ""

    def not_in_full_screen(self) -> bool:
        return bool(self.settings.get("attention_full_screen", True))

    def pick(self) -> str:
        """The lights setting as saved, or "" (all) when it names something that isn't there any more."""
        try:
            return clean_lights(self.settings.get("attention_lights"),
                                [g["name"] for g in self.m.my_groups()], self.m.devices)
        except ValueError:
            return ""

    def chosen(self) -> list[str]:
        """The lights a pulse may take: the choice, without the ones you leave alone (the manager's rule)."""
        pick = self.pick()
        try:
            if pick.startswith("group:"):
                return self.m.targets(self.m.group_lights(pick[6:]))
            if pick.startswith("light:"):
                return self.m.targets([pick[6:]])
            return self.m.targets()
        except ValueError:
            return []

    # ---- what the hook tells ------------------------------------------------------------------

    def on_message(self, wparam: int, lparam: int) -> None:
        """A shell hook message (on the hook's thread): quick, and never raises."""
        try:
            heard = decode(wparam, lparam)
            if heard is None or not self.enabled():
                return
            kind, hwnd = heard
            if kind == "front":
                if self._glow is not None:
                    exe, _ = self._programs(hwnd)
                    self.fronted(exe, hwnd)
                return
            exe, pid = self._programs(hwnd)
            self.flashed(exe, pid, hwnd)
        except Exception:
            log.debug("attention: message not handled", exc_info=True)

    def flashed(self, exe: str, pid: int, hwnd: int = 0, now: float | None = None) -> bool:
        """A program's window flashes. Whether the lights are going to pulse for it."""
        now = time.monotonic() if now is None else now
        exe = (exe or "").lower()
        if not exe or exe in OWN_EXES or (pid and pid == self._own_pid):
            return False
        if not self.enabled() or self._stop.is_set():
            return False
        quiet = getattr(self.m, "quiet", None)
        if quiet is not None and quiet.holds(PROGRAM):
            return False                       # (quiet hours: a program's pulse stays dark)
        with self._lock:
            if self._pulses:
                return False                    # (one pulse at a time: never more than three swells a second)
            if self.m.show_running():
                return False                    # (the light show owns the lights)
            if self.not_in_full_screen() and self._game_full_screen():
                return False
            lights = self._takeable(self.chosen())
            glow_id = self.glow_light() if self.glow_wanted() else ""
            glow_light = self._takeable([glow_id]) if glow_id else []
            if not lights and not glow_light:
                return False
            if not self.gate.allow(exe, now):
                return False
            color, soft = color_for(exe, self.other_color()), self.soft()
            for dev_id in lights:
                dev, st = self.m.devices[dev_id], self.m.states[dev_id]
                self._pulses[dev_id] = Pulse(now, color, soft, st, st.brightness,
                                             FAST_STEP if getattr(dev, "fades", False) else SLOW_STEP)
            if glow_light:
                if self._glow is not None and self._glow.painted and self._glow.dev_id != glow_light[0]:
                    self._send(self._glow.dev_id, None)
                st = self.m.states[glow_light[0]]
                self._glow = Glow(glow_light[0], color, exe, hwnd, now + duration(soft), now + duration(soft) + GLOW_SECONDS, st)
            self._mark()
        self._wake.set()
        # (for "Why did my lights change?": once per pulse, so the 20 seconds the gate keeps between two of a program's are the cap)
        self.m.note(f"{program_name(exe)} wants your attention", "Program flash", [*lights, *glow_light])
        return True

    def fronted(self, exe: str, hwnd: int) -> None:
        """A window came to the front: the glow is over when it is the program that flashed."""
        with self._lock:
            glow = self._glow
            if glow is not None and (hwnd == glow.hwnd or (exe and exe.lower() == glow.exe)):
                self._end_glow()
                self._mark()

    def notify(self, color: str, ids: list[str] | None = None, rounds: int = 1, now: float | None = None) -> int:
        """A pulse asked for by a command or a link (commandline.py --flash, remote.py /do/flash): a
        doorbell, a finished download, a message from Home Assistant. The same soft swells in `color`,
        `rounds` times, on `ids` (None: every light), whether or not the switch for programs is on.
        It goes first: a program's pulse that runs is ended. Lights that are off or that you leave
        alone are passed by, and the light show keeps its lights. Quiet hours (quiet.py) are for the callers
        to look at: a person's Find me and the Test buttons always show. How many lights pulse; ValueError
        when none can. A caller that wants this pulse in "Why did my lights change?" says so with telling()
        around the call (one entry for the whole notification, however many rounds; none without it)."""
        color = clean_color(color)
        if not color:
            raise ValueError("A color looks like #00ff00")
        rounds = max(1, min(MAX_ROUNDS, int(rounds)))
        now = time.monotonic() if now is None else now
        if self._stop.is_set():
            raise ValueError("Glowstage is closing")
        with self._lock:
            if self.m.show_running():
                raise ValueError("The light show has the lights now")
            lights = self._takeable(self.m.targets(ids))
            if not lights:
                raise ValueError("No light can show it now: they're off or left alone")
            soft = self.soft()
            for dev_id in [d for d in self._pulses if d not in lights]:
                del self._pulses[dev_id]          # (a program's pulse ends where this one doesn't go)
                self._send(dev_id, None)
            for dev_id in lights:
                dev, st = self.m.devices[dev_id], self.m.states[dev_id]
                self._pulses[dev_id] = Pulse(now, color, soft, st, st.brightness,
                                             FAST_STEP if getattr(dev, "fades", False) else SLOW_STEP,
                                             rounds=rounds, asked=True)
            self._mark()
            self._ensure_thread()
        self._wake.set()
        why = getattr(_telling, "why", "")
        if why:
            self.m.note(why, getattr(_telling, "by", "") or "Pulse asked for", lights)
        return len(lights)

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="attention", daemon=True)
                self._thread.start()

    def _game_full_screen(self) -> bool:
        try:
            return self._full_screen() == "game"
        except Exception:
            return False

    def _takeable(self, ids: list[str]) -> list[str]:
        """Of these lights the ones that may take a color now: online, on, nothing else holds them."""
        m, out = self.m, []
        for dev_id in ids:
            dev, st = m.devices.get(dev_id), m.states.get(dev_id)
            if dev is None or st is None or not dev.online or not st.on or m.is_locked(dev_id) or dev_id in _held(m):
                continue
            if dev_id in m._identifying or _shows_something(m, dev_id) or dev_id in out:
                continue
            out.append(dev_id)
        return out

    # ---- the thread -----------------------------------------------------------------------

    def start(self) -> None:
        """Called when the app starts and whenever the setting changes."""
        self.changed()

    def changed(self) -> None:
        """The switch (or another setting) changed: start or stop listening, let go of what's ours
        when it is off."""
        if self._stop.is_set():
            return
        if not self.enabled():
            self._hook.stop()
            self.failed = False
            self.release()
            self.gate.forget()
            return
        if not self._hook.running():
            self.failed = not self._hook.start()
        self._ensure_thread()
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._hook.stop()
        self.release()
        self._wake.set()

    def _run(self) -> None:
        while True:
            with self._lock:            # (decided under the lock notify takes: a pulse it adds is never lost)
                if self._stop.is_set() or not (self.enabled() or self.active()):
                    self.release()
                    self._thread = None
                    return
            try:
                wait = self.tick(time.monotonic())
            except Exception:
                log.exception("attention: a step failed")
                self.release()
                wait = IDLE
            if not self.enabled() and not self.active():
                continue                # (a notification is over and the switch is off: end now, not after IDLE)
            self._wake.wait(wait)
            self._wake.clear()

    @property
    def painted(self) -> frozenset:
        """The lights that are ours right now: the stream must leave them alone (manager.stream_targets).
        A single value that is replaced as a whole, so the engine never has to wait for a lock."""
        return self._painted

    def _mark(self) -> None:
        ids = set(self._pulses)
        if self._glow is not None and self._glow.painted:
            ids.add(self._glow.dev_id)
        was, self._painted = self._painted, frozenset(ids)
        self._shown = {k: v for k, v in self._shown.items() if k in ids}     # (only what is still ours)
        if self._painted != was:
            self._nudge_battery()

    def _nudge_battery(self) -> None:
        """A pulse or a glow began or ended on a light: on battery that light keeps its brightness while it shows one (or a
        signal would show dim, or not at all), so battery.py looks at its ceilings again now and a moment later. Takes no lock."""
        low = getattr(self.m, "battery", None)
        if low is not None:
            low.nudge()

    def active(self) -> bool:
        with self._lock:
            return bool(self._pulses) or self._glow is not None

    def tick(self, now: float) -> float:
        """One step: send the colors that are due, give back what is over. Returns how long to wait
        before the next one."""
        with self._lock:
            try:
                return self._step(now)
            finally:
                self._mark()

    def _step(self, now: float) -> float:
        if self._stop.is_set() or (self.active() and self.m.show_running()) or (
                not self.enabled() and not any(p.asked for p in self._pulses.values())):
            self.release()               # (a notification runs to its end with the switch off; the rest stops)
            return IDLE
        wait = IDLE
        for dev_id in list(self._pulses):
            pulse = self._pulses[dev_id]
            state = self._status(dev_id, pulse.st)
            t = now - pulse.start
            if state != "ok" or not 0 <= t < duration(pulse.soft) * pulse.rounds:
                del self._pulses[dev_id]
                glow = self._glow
                if state == "changed":
                    continue                    # (you changed it: its new state is already showing)
                if state == "ok" and glow is not None and glow.dev_id == dev_id and glow.st is pulse.st:
                    self._paint_glow(glow)      # (the pulse is over: on to the glow)
                else:
                    self._send(dev_id, None)
                continue
            if now - pulse.sent >= pulse.step:
                pulse.sent = now
                self._send(dev_id, pulse.color, level(t % duration(pulse.soft), pulse.own, pulse.soft), expected=pulse.st)
            wait = min(wait, pulse.step)
        glow = self._glow
        if glow is not None:
            state = self._status(glow.dev_id, glow.st)
            if now >= glow.until or state not in ("ok", "offline"):
                self._end_glow(give_back=state != "changed")
            elif now >= glow.armed and not glow.painted and glow.dev_id not in self._pulses:
                self._paint_glow(glow)
            glow = self._glow
            if glow is not None:
                wait = min(wait, max(0.02, glow.armed - now) if not glow.painted else max(0.05, min(1.0, glow.until - now)))
        return wait

    def _status(self, dev_id: str, st) -> str:
        """"ok" (the light is there, on, unlocked, and in the state we found), "changed" (you changed
        its state meanwhile: let it go, it is showing your change), "offline" (not there for now: the
        glow waits for it, see repaint) or "gone" (off, locked, or the light that shows the mute)."""
        m = self.m
        if m.states.get(dev_id) is not st:
            return "changed"
        dev = m.devices.get(dev_id)
        if dev is None or not st.on or m.is_locked(dev_id) or dev_id in _held(m) or _shows_something(m, dev_id):
            return "gone"           # (the mute is red on its light: nothing of ours goes over it, see _send)
        return "ok" if dev.online else "offline"

    def _paint_glow(self, glow: Glow) -> None:
        glow.painted = True
        self._send(glow.dev_id, glow.color, glow_level(glow.st.brightness), expected=glow.st)

    def _end_glow(self, give_back: bool = True) -> None:
        glow, self._glow = self._glow, None
        if glow is not None and glow.painted and give_back and glow.dev_id not in self._pulses:
            self._send(glow.dev_id, None)

    def effective(self, dev_id: str, st):
        """What this light shows now: the plain color we hold it in while it is ours (and still in the
        state we found), else its own state. The key overlays send a light "its state again" when
        their keys change; for a light that glows for a program that has to be the glow, or the first Caps
        Lock would give it its own look back (see micmute.effective, which asks this)."""
        held = self._shown.get(dev_id)
        return held[1] if held is not None and st is not None and held[0] is st else st

    def repaint(self, dev_id: str) -> None:
        """A light that is ours came back (it was off line) and got its state again: our color over it again.
        Takes no lock of ours: the manager calls it with its own lock held."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            shown = self.effective(dev_id, st)
            if worker is not None and shown is not st and not _shows_something(m, dev_id):
                worker.submit(shown, instant=True)

    def release(self) -> None:
        """Give every light back: its own state again."""
        with self._lock:
            ids = set(self._pulses)
            if self._glow is not None and self._glow.painted:
                ids.add(self._glow.dev_id)
            self._pulses.clear()
            self._glow = None
            was, self._painted = self._painted, frozenset()
            self._shown = {}
            for dev_id in ids:
                self._send(dev_id, None)
            if was:
                self._nudge_battery()

    def _send(self, dev_id: str, color: str | None, brightness: int = 100, expected=None) -> bool:
        """A plain color on the light, or with None its real state again (nothing is saved). With
        `expected`, the color only goes when the light's state is still that one. Checked and handed to
        the worker under the manager's lock, which a change of yours holds while it swaps the state and
        sends it: so your change can't slip in between and then be painted over by the pulse."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            if worker is None or st is None or (color is not None and expected is not None and st is not expected):
                return False
            if color is not None and _shows_something(m, dev_id):
                return False            # (the mute is red on this light: no pulse goes over it)
            try:
                if color is None:
                    self._shown.pop(dev_id, None)
                    worker.submit(m.micmute.effective(dev_id, st), instant=True)     # (red again, when this light shows the mute)
                else:
                    shown = st.patched({"on": True, "mode": "color", "color": color, "pulse": 0, "brightness": brightness})
                    self._shown[dev_id] = (st, shown)
                    worker.submit(shown, instant=True)
            except Exception:
                log.debug("attention: a light wouldn't take it", exc_info=True)
                return False
        return True

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        return {"on": self.enabled(), "lights": self.pick(), "color": self.other_color(), "glow": self.glow_wanted(),
                "glowLight": self.glow_light(), "fullScreen": self.not_in_full_screen(), "failed": self.failed,
                "groups": [g["name"] for g in self.m.my_groups()],
                "programs": [{"name": n, "color": c} for n, _, c in PROGRAMS]}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        pick = self.pick()
        where = "all lights" if not pick else f"group {pick[6:]}" if pick.startswith("group:") else f"light {pick[6:]}"
        parts = [where, f"glow on {self.glow_light()}" if self.glow_wanted() and self.glow_light() else "",
                 "not in a full-screen game" if self.not_in_full_screen() else "",
                 "the hook was refused" if self.failed else ""]
        return "on (" + ", ".join(p for p in parts if p) + ")"


def _held(m) -> set[str]:
    """The light OK to wake holds for the night (oktowake.py): a child's bedside lamp, so no pulse goes on it."""
    held = getattr(m, "held_ids", None)
    return held() if held is not None else set()


def _shows_something(m, dev_id: str) -> bool:
    """Does this light show the muted microphone (micmute.py), that you are busy (busy.py), that the internet is down
    (netwatch.py), that rain is on the way (rainwatch.py), that the air outside is poor (airwatch.py) or that the battery is low (battery.py)? None of them has a
    pulse go over it."""
    busy, net = getattr(m, "busy", None), getattr(m, "netwatch", None)
    rain, low = getattr(m, "rainwatch", None), getattr(m, "battery", None)
    air = getattr(m, "airwatch", None)
    return (dev_id == m.micmute.painted or (busy is not None and dev_id == busy.painted) or (net is not None and dev_id == net.painted)
            or (rain is not None and dev_id == rain.painted) or (air is not None and dev_id == air.painted) or (low is not None and dev_id == low.painted))


def _full_screen() -> str | None:
    from .automations import full_screen
    return full_screen()[0]

