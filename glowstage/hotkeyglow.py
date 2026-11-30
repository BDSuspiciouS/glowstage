"""Your Glowstage hotkeys on your keyboard, while you hold their modifiers (Setup → App, "Show my
Glowstage keys on the keyboard while I hold Ctrl+Alt+Shift").

People forget which keys do what. Hold the modifiers your hotkeys use (Ctrl+Alt+Shift out of the
box) for about half a second, and the keys of a per-key keyboard that have a Glowstage hotkey light
up, in a calm color per kind: presets lavender, lights and brightness warm white, the timers teal,
the rest soft blue. Let go and the keyboard is back at once. The half second keeps it from lighting
up in a normal shortcut like Ctrl+Shift+T.

Windows says which modifiers are down (GetAsyncKeyState), about 15 times a second, by a small thread
that only runs while the setting is on, the hotkeys are on and there is a keyboard to show it on.
That never sits between your keyboard and your programs (no keyboard hook), and nothing is logged
or kept: only "the modifiers are held, and since when" lives in memory.

The keys are found and drawn the way volume.py shows the volume on the number row (and lockkeys.py
Caps Lock): on top of any look in every frame, and for a keyboard that shows a plain color by sending
it its color again when the keys come and go. It goes on top of the other key overlays.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections import Counter

from . import hotkeys
from .colors import RGB, scale
from .lockkeys import find_leds

log = logging.getLogger(__name__)

POLL = 1 / 15           # seconds between two looks at the modifiers
HOLD = 0.5              # the modifiers must be held this long before the keys light up
VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN = 0x10, 0x11, 0x12, 0x5B, 0x5C

# The color per kind of key (calm, and apart from each other).
PRESET: RGB = (150, 110, 255)       # a preset: lavender
POWER: RGB = (255, 226, 170)        # lights on or off, brighter, darker: warm white
TIMER: RGB = (40, 200, 190)         # the focus timer, the breathing exercise, the sleep timer: teal
OTHER: RGB = (90, 150, 255)         # everything else: soft blue
COLORS = {"preset": PRESET, "power": POWER, "timer": TIMER, "other": OTHER}

_POWER = {"lights", "pc_power", "room_power", "brighter", "darker"}
_TIMER = {"focus", "breathe", "sleep"}


def kind_of(action: str) -> str:
    """"preset", "power", "timer" or "other"."""
    if action.startswith(hotkeys.NAMED) or action.startswith("preset_") or action in ("next_preset", "prev_preset"):
        return "preset"
    if action in _POWER:
        return "power"
    if action in _TIMER:
        return "timer"
    return "other"


# ---- where the keys are ----------------------------------------------------------------------
# Every key a hotkey can have, named as hotkeys.py names it: virtual key (from hotkeys.KEY_VK),
# OpenRGB names, and Razer's grid spot (row, column). QMK boards go by the virtual key through
# keys.py (which knows no numpad and no F13 to F24, so those light nothing there).

VKS = dict(hotkeys.KEY_VK)
_OPENRGB = {"Up": ("Up Arrow", "Up"), "Down": ("Down Arrow", "Down"), "Left": ("Left Arrow", "Left"),
            "Right": ("Right Arrow", "Right"), "PageUp": ("Page Up", "PgUp"), "PageDown": ("Page Down", "PgDn"),
            "Insert": ("Insert", "Ins"), "Delete": ("Delete", "Del"), "Home": ("Home",), "End": ("End",),
            "Space": ("Space",), "Tab": ("Tab",)}
NAMES = {k: _OPENRGB.get(k, (k,)) for k in VKS if not k.startswith("Num")}
NAMES.update({f"Num{n}": (f"Number Pad {n}", f"Numpad {n}") for n in range(10)})     # (the numpad's signs share one plain name: left out)
SPOTS = {**{f"F{n}": (0, 2 + n) for n in range(1, 13)},
         **{c: (1, 2 + i) for i, c in enumerate("1234567890")},
         **{c: (2, 2 + i) for i, c in enumerate("QWERTYUIOP")},
         **{c: (3, 2 + i) for i, c in enumerate("ASDFGHJKL")},
         **{c: (4, 3 + i) for i, c in enumerate("ZXCVBNM")},
         "Tab": (2, 1), "Space": (5, 7), "Insert": (1, 15), "Home": (1, 16), "PageUp": (1, 17),
         "Delete": (2, 15), "End": (2, 16), "PageDown": (2, 17),
         "Up": (4, 16), "Left": (5, 15), "Down": (5, 16), "Right": (5, 17)}


def key_leds(dev) -> dict[str, int]:
    """Which pixel of this light is each key a hotkey can use: {"L": 53, ...}; {} for what isn't a keyboard."""
    return find_leds(dev, VKS, NAMES, SPOTS)


# ---- which keys, and the modifiers ------------------------------------------------------------

def mods_text(mods: int) -> str:
    """"Ctrl+Alt+Shift" for the modifier bits."""
    return "+".join(name for name, bit in hotkeys.MODIFIERS if mods & bit)


def plan(settings: dict, preset_names) -> tuple[int, dict[str, str]]:
    """(the modifiers to hold, {key name: kind}): the modifiers most of your hotkeys use (the default
    ones when it's a tie: more modifiers first), and the keys of the hotkeys that have exactly those."""
    found = []
    for action, text in hotkeys.keys_from(settings, preset_names).items():
        if not text:
            continue
        try:
            mods, vk = hotkeys.parse_combo(text, check=False)
        except ValueError:
            continue
        if mods and vk in hotkeys.VK_NAME:
            found.append((action, mods, hotkeys.VK_NAME[vk]))
    if not found:
        return 0, {}
    count = Counter(m for _, m, _ in found)
    main = max(count, key=lambda m: (count[m], bin(m).count("1"), m))
    return main, {name: kind_of(action) for action, m, name in found if m == main}


def _async_key_state():
    get = ctypes.WinDLL("user32").GetAsyncKeyState
    get.argtypes = [ctypes.c_int]
    get.restype = ctypes.c_short
    return get


def read_mods(get=None) -> int:
    """The modifiers (hotkeys.MOD_*) that are down right now. `get` is GetAsyncKeyState (a fake in tests)."""
    get = get or _async_key_state()
    down = lambda vk: bool(get(vk) & 0x8000)
    mods = 0
    if down(VK_CONTROL):
        mods |= hotkeys.MOD_CONTROL
    if down(VK_MENU):
        mods |= hotkeys.MOD_ALT
    if down(VK_SHIFT):
        mods |= hotkeys.MOD_SHIFT
    if down(VK_LWIN) or down(VK_RWIN):
        mods |= hotkeys.MOD_WIN
    return mods


# ---- the watcher -----------------------------------------------------------------------------

class HotkeyGlow:
    def __init__(self, manager, get_state=None, clock=time.monotonic):
        self.m = manager
        self._get = get_state              # GetAsyncKeyState, made on first use
        self.clock = clock
        self._since: float | None = None   # when the modifiers were first seen held
        self._lit: dict[str, str] = {}     # the keys to show now ({key name: kind}); {} = none
        self._known: dict[str, tuple] = {}       # light id -> (what it was made of, its keys)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()

    # ---- the setting --------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        """The setting is on, and so are the hotkeys (without them there is nothing to show)."""
        return bool(self.settings.get("hotkey_keys_glow")) and bool(self.settings.get("hotkeys"))

    def combo(self) -> tuple[int, dict[str, str]]:
        return plan(self.settings, self.m.preset_names())

    # ---- which lights ---------------------------------------------------------------------

    def leds(self, dev) -> dict[str, int]:
        """key_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, key_leds(dev))
        return hit[1]

    def keyboards(self, online: bool = True) -> list:
        """The lights that have keys of a hotkey."""
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and self.leds(d)]

    def wanted(self) -> bool:
        """The watcher runs only while the setting and the hotkeys are on and there is a keyboard."""
        return self.enabled() and bool(self.keyboards())

    # ---- what a frame gets ----------------------------------------------------------------

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The hotkey keys of this light while the modifiers are held, at this brightness (percent); None otherwise."""
        lit = self._lit
        if not lit or not self.enabled():
            return None
        found = self.leds(dev)
        if not found:
            return None
        f = level / 100
        out = {found[k]: scale(COLORS[kind], f) for k, kind in lit.items() if k in found}
        return out or None

    # ---- the thread -----------------------------------------------------------------------

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the setting change."""
        if self._stop.is_set() or not self.wanted():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="hotkeyglow", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """The setting (or the hotkeys) changed: start looking, or let the keys go."""
        self.sync()
        self.poll()

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._guard:
                if not self.wanted():
                    self._thread = None
                    break
            try:
                self.poll()
            except Exception:
                log.exception("hotkey keys: a look failed")
            self._stop.wait(POLL)
        self.poll()         # (the keys go when it stops)

    def poll(self, now: float | None = None) -> None:
        """Look at the modifiers once. The keys come when they have been held for HOLD seconds and go the
        moment one is let go; plain-color keyboards are sent their color again when that changes."""
        now = self.clock() if now is None else now
        before = self._lit
        lit: dict[str, str] = {}
        if self.wanted():
            if self._get is None:
                self._get = _async_key_state()
            held = read_mods(self._get)
            main, keys = self.combo() if held else (0, {})      # (what the hotkeys are is only looked up while a modifier is down: 15 times a second)
            if main and keys and held == main:
                if self._since is None:
                    self._since = now
                if now - self._since >= HOLD:
                    lit = keys
            else:
                self._since = None
        else:
            self._since = None
        self._lit = lit
        if lit != before:
            self.reapply()

    def reapply(self) -> None:
        """Keyboards that show a plain color aren't redrawn by themselves: send them their color again.
        Not the ones Glowstage hasn't driven this session, or that run the keyboard's own lighting."""
        m = self.m
        with m.lock:
            for dev in self.keyboards():
                st = m.micmute.effective(dev.id, m.states.get(dev.id))      # (red, while this light shows the mute: micmute.py)
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and not st.pulses_plain and dev.id in m._applied:
                    worker.submit(st, instant=True)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        main, _ = self.combo()
        mods = main or hotkeys.MOD_CONTROL | hotkeys.MOD_ALT | hotkeys.MOD_SHIFT
        return {"on": bool(self.settings.get("hotkey_keys_glow")), "mods": mods_text(mods),
                "keyboards": [{"id": d.id, "name": d.name} for d in self.keyboards()], "shown": bool(self._lit)}

    def summary(self) -> str:
        if not self.settings.get("hotkey_keys_glow"):
            return "off"
        if not self.settings.get("hotkeys"):
            return "on (hotkeys are off)"
        boards = ", ".join(d.name for d in self.keyboards()) or "no keyboard it knows the keys of"
        return f"on ({boards})"
