"""Caps Lock, Num Lock and Scroll Lock on a keyboard whose keys Glowstage lights one by one.

A keyboard that Glowstage drives key by key loses its own indicator lights: you can't see any more
whether Caps Lock is on. So while a lock is on, its key shows it, on top of whatever look runs.

Windows says which locks are on (GetKeyState; the low bit is "toggled on"). That is asked four
times a second, by a small thread that only runs while the setting is on and there is a keyboard
to show it on. Asking never sits between the keyboard and your programs.

Only keyboards whose key position is known get it, and no other light is touched:
  - QMK keyboards (the MCHOSE GX87): the layout in qmk_keyboard.LAYOUTS says where each key is;
    the spot of Caps Lock and Scroll Lock comes from keys.py, the table the Typing ripples use.
  - OpenRGB keyboards, when OpenRGB names the key ("Key: Caps Lock").
  - Razer keyboards (Chroma's 6 x 22 grid, where Caps Lock, Num Lock and Scroll Lock have fixed places).
  - SteelSeries keyboards: not yet, the key positions of its 22 x 6 bitmap aren't known.

How it gets on the keys: the effect engine puts it into each frame (engine._frame) before the
softening, balance and send, so it follows the night limit and the rest. A plain color isn't
streamed, so Device.show_plain sends one frame with the color and the lit keys instead of a
"whole keyboard" color, and the watcher sends the keyboard its color again when a lock changes.
"""

from __future__ import annotations

import ctypes
import logging
import re
import threading

from . import keys as key_table
from .colors import RGB, hex_to_rgb, scale

log = logging.getLogger(__name__)

LOCKS = ("caps", "num", "scroll")
LABELS = {"caps": "Caps Lock", "num": "Num Lock", "scroll": "Scroll Lock"}
VK = {"caps": 0x14, "num": 0x90, "scroll": 0x91}      # VK_CAPITAL, VK_NUMLOCK, VK_SCROLL
POLL = 0.25               # seconds between two looks at the locks
WHITE: RGB = (255, 255, 255)
NEAR = 0.6                # a known key counts as this LED when it sits within this many key widths
RAZER_KEYS = {"caps": (3, 1), "num": (1, 18), "scroll": (0, 16)}   # Chroma's keyboard grid: (row, column); the number pad takes the last four columns, 18 to 21


def _key_state():
    get = ctypes.WinDLL("user32").GetKeyState
    get.argtypes = [ctypes.c_int]
    get.restype = ctypes.c_short
    return get


def read_locks(get=None, which=LOCKS) -> set[str]:
    """The locks (of `which`) that are on right now. `get` is GetKeyState (a fake in tests)."""
    get = get or _key_state()
    return {name for name in which if get(VK[name]) & 1}


def clean_which(value) -> list[str]:
    """The locks that may be shown: the known ones, in the usual order."""
    return [n for n in LOCKS if n in (value if isinstance(value, (list, tuple, set)) else [])]


def clean_color(value) -> str:
    """"" (white) or #rrggbb."""
    value = str(value or "").strip().lower()
    if value and not re.fullmatch(r"#[0-9a-f]{6}", value):
        raise ValueError("Choose a color from the list")
    return value


# ---- where the keys are ----------------------------------------------------------------------

def _plain(name: str) -> str:
    """"Key: Caps Lock" -> "capslock"."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^\s*key\s*:", "", str(name or "").lower()))


def _by_name(dev, labels=LABELS) -> dict[str, int]:
    """OpenRGB: the LED that is named after the key (`labels`: key -> a name, or several). (Not the
    motherboard's headers: their pixels are only some of the device's LEDs.)"""
    if getattr(dev, "zone_names", None):
        return {}
    wanted = {_plain(label): name for name, names in labels.items()
              for label in ([names] if isinstance(names, str) else names)}
    out: dict[str, int] = {}
    for i, led in enumerate(getattr(getattr(dev, "_dev", None), "leds", None) or []):
        name = wanted.get(_plain(getattr(led, "name", "")))
        if name and name not in out and i < dev.pixel_count:
            out[name] = i
    return out


def _by_layout(dev, vks=VK) -> dict[str, int]:
    """QMK: the pixel nearest to where keys.py puts the key, when one is close enough."""
    geometry = (getattr(dev, "fixture", None) or {}).get("geometry")
    if not geometry:
        return {}
    out: dict[str, int] = {}
    for name, vk in vks.items():
        at = key_table.KEYS.get(vk)        # (a tenkeyless board has no Num Lock: nothing is lit then)
        if not at:
            continue
        best, far = None, NEAR
        for i, (x, y) in enumerate(geometry):
            d = (((x - at[0]) * key_table.WIDTH) ** 2 + ((y - at[1]) * key_table.HEIGHT) ** 2) ** 0.5
            if d <= far:
                best, far = i, d
        if best is not None:
            out[name] = best
    return out


def _razer(dev, spots=RAZER_KEYS) -> dict[str, int]:
    """Razer's keyboard: pixels run column by column (RazerLight), 6 rows by 22 columns."""
    if getattr(dev, "type_id", "") != "keyboard" or (getattr(dev, "rows", 0), getattr(dev, "cols", 0)) != (6, 22):
        return {}
    return {name: c * 6 + r for name, (r, c) in spots.items()}


def find_leds(dev, vks=VK, labels=LABELS, spots=RAZER_KEYS) -> dict[str, int]:
    """Which pixel of this light is each lock's key: {"caps": 53, ...}; {} for anything that isn't
    a keyboard Glowstage knows the keys of. The three tables say what to look for (virtual key,
    OpenRGB name, Razer grid spot); micmute.py asks for other keys the same way."""
    if not getattr(dev, "pixel_count", 0):
        return {}
    kind = getattr(dev, "kind", "")
    if kind == "openrgb":
        return _by_name(dev, labels)
    if kind == "qmk":
        return _by_layout(dev, vks)
    if kind == "razer":
        return _razer(dev, spots)
    return {}


# ---- the watcher -----------------------------------------------------------------------------

class LockKeys:
    def __init__(self, manager, get_state=None):
        self.m = manager
        self._get = get_state              # GetKeyState, made on first use
        self._on: frozenset[str] = frozenset()   # the locks to show now (on, and chosen)
        self._known: dict[str, tuple] = {}       # light id -> (what it was made of, its keys)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()

    # ---- the setting --------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("lock_keys"))

    def chosen(self) -> list[str]:
        which = self.settings.get("lock_keys_which")
        return clean_which(LOCKS if which is None else which)

    def color(self) -> RGB:
        try:
            value = clean_color(self.settings.get("lock_keys_color"))
        except ValueError:
            value = ""
        return hex_to_rgb(value) if value else WHITE

    # ---- which lights ---------------------------------------------------------------------

    def leds(self, dev) -> dict[str, int]:
        """find_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, find_leds(dev))
        return hit[1]

    def keyboards(self, online: bool = True) -> list:
        """The lights that have at least one of the keys."""
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and self.leds(d)]

    def wanted(self) -> bool:
        return self.enabled() and bool(self.chosen()) and bool(self.keyboards())

    # ---- what a frame gets ----------------------------------------------------------------

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The pixels of this light to light for the locks that are on, at this brightness (percent);
        None when nothing is to be shown (nearly always: one look at a frozenset)."""
        on = self._on
        if not on:
            return None
        leds = self.leds(dev)
        lit = scale(self.color(), level / 100)
        out = {leds[name]: lit for name in on if name in leds}
        return out or None

    # ---- the thread -----------------------------------------------------------------------

    def sync(self) -> None:
        """Start the watcher when it's wanted, and let go of the keys when it isn't. Cheap: called
        whenever the lights or the setting change."""
        if self._stop.is_set():
            return
        if self.wanted():
            with self._guard:
                if self._thread is None or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._run, name="lockkeys", daemon=True)
                    self._thread.start()
        elif self._on:
            self._set(frozenset())

    def changed(self) -> None:
        """The setting changed: look at once, and show it."""
        self.sync()
        if self.wanted():
            self.poll(force=True)
        elif self._on:
            self._set(frozenset())

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.wanted():
                with self._guard:
                    if not self.wanted():           # (still no: end here; sync starts a new one when it's wanted again)
                        self._thread = None
                        break
                continue
            try:
                self.poll()
            except Exception:
                log.exception("lock keys: reading the locks failed")
            self._stop.wait(POLL)
        if self._on:
            self._set(frozenset())

    def poll(self, force: bool = False) -> None:
        """Ask Windows; show the change, if there is one."""
        if self._get is None:
            self._get = _key_state()
        now = frozenset(read_locks(self._get, self.chosen()))
        if now != self._on or force:
            self._set(now)

    def _set(self, now: frozenset[str]) -> None:
        self._on = now
        self.reapply()

    def reapply(self) -> None:
        """Lights that show a plain color aren't redrawn by themselves: send them their color again
        (the effects are drawn every frame anyway). Not the ones Glowstage hasn't driven this session,
        or that run the keyboard's own lighting: they aren't ours to draw on."""
        m = self.m
        with m.lock:
            for dev in self.keyboards():
                st = m.micmute.effective(dev.id, m.states.get(dev.id))      # (red, while this light shows the mute: micmute.py)
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and dev.id in m._applied:
                    worker.submit(st, instant=True)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        found = [{"id": d.id, "name": d.name, "locks": [LABELS[n] for n in LOCKS if n in self.leds(d)]}
                 for d in self.keyboards()]
        return {"on": self.enabled(), "which": self.chosen(), "color": self.settings.get("lock_keys_color") or "",
                "keyboards": found}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        names = ", ".join(LABELS[n] for n in self.chosen()) or "no lock chosen"
        boards = ", ".join(d.name for d in self.keyboards()) or "no keyboard it knows the keys of"
        return f"on ({names}; {boards}" + (f"; showing {', '.join(LABELS[n] for n in LOCKS if n in self._on)}" if self._on else "") + ")"
