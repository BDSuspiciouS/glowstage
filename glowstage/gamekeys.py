"""The keys you play with, lit while you play (Setup → App, "Light up my game keys while I play").

While a game is on, W, A, S and D glow on a per-key keyboard, on top of whatever look runs, the way Razer
Synapse and iCUE do it. A warm white out of the box, or a color you pick. Space, Shift, Ctrl, Q E R F,
1 to 5 and the arrow keys can be added. A game is over a few seconds after it is gone and the keys go
back to the look.

"A game is on" is what the automatic looks already know (automations.py, playing()): a full-screen game,
or a connected one (CS2, League of Legends, Dota 2, Rocket League, a racing game, Elite Dangerous, War
Thunder). It works without an automatic look being switched on for games, and it changes no light by
itself: only these keys. A small thread asks once a second, only while the setting is on and there is
a keyboard to show it on. Nothing is logged or kept.

The keys are found and drawn the way hotkeyglow.py draws its keys (and lockkeys.py Caps Lock): on top
of any look in every frame, and for a keyboard that shows a plain color by sending it its color again
when the keys come and go. They sit under every other key overlay: a lock key, the volume, a timer,
the muted microphone and the hotkey keys win on a key they share. The night limit holds for them (the
brightness they get is the light's), and a light you leave alone (locked), or that is off, gets nothing.
"""

from __future__ import annotations

import logging
import threading
import time

from . import hotkeyglow
from .colors import RGB, hex_to_rgb, scale
from .lockkeys import clean_color, find_leds

log = logging.getLogger(__name__)

POLL = 1.0              # seconds between two looks at whether a game is on
ON_CONNECTED = 1.0      # a connected game has to be on this long (it says so itself: a moment is enough)
ON_SCREEN = 3.0         # a full-screen game this long (alt-tabbing through one shouldn't flick the keys)
OFF_AFTER = 6.0         # the keys go this long after the game is gone (a pause or a loading screen isn't the end)
WARM: RGB = (255, 226, 170)        # the color of the keys: a warm white that stands out on most looks

BASE = ("W", "A", "S", "D")
# What can be added, in the order the window lists it: id -> (what it says, the keys).
MORE = {
    "space": ("Space", ("Space",)),
    "shift": ("Shift", ("LShift",)),
    "ctrl": ("Ctrl", ("LCtrl",)),
    "qerf": ("Q, E, R and F", ("Q", "E", "R", "F")),
    "numbers": ("1 to 5", ("1", "2", "3", "4", "5")),
    "arrows": ("the arrow keys", ("Up", "Left", "Down", "Right")),
}

# Where the keys are: virtual key, OpenRGB names, Razer's grid spot (row, column). Most come from
# hotkeyglow.py's tables; Left Shift and Left Ctrl are the two it has no use for.
KEYS = BASE + tuple(k for _, ks in MORE.values() for k in ks)
VKS = {**{k: hotkeyglow.VKS[k] for k in KEYS if k in hotkeyglow.VKS}, "LShift": 0xA0, "LCtrl": 0xA2}
NAMES = {**{k: hotkeyglow.NAMES[k] for k in KEYS if k in hotkeyglow.NAMES},
         "LShift": ("Left Shift",), "LCtrl": ("Left Control", "Left Ctrl")}
SPOTS = {**{k: hotkeyglow.SPOTS[k] for k in KEYS if k in hotkeyglow.SPOTS}, "LShift": (4, 1), "LCtrl": (5, 1)}


def clean_more(value) -> list[str]:
    """The extra keys that may be lit: the known groups, in the usual order (anything else is dropped)."""
    return [n for n in MORE if n in (value if isinstance(value, (list, tuple, set)) else [])]


def key_leds(dev) -> dict[str, int]:
    """Which pixel of this light is each game key: {"W": 31, ...}; {} for what isn't a keyboard Glowstage knows."""
    found = find_leds(dev, VKS, NAMES, SPOTS)
    return found if all(k in found for k in BASE) else {}      # (a board without WASD isn't one to play on)


class GameKeys:
    def __init__(self, manager, source=None, clock=time.monotonic):
        self.m = manager
        self.clock = clock
        self._source = source              # () -> "" or what says a game is on; automations.playing by default
        self._seen: tuple[bool, float, str] = (False, 0.0, "")   # a game is on (as last seen), since, which
        self._on = False                   # ... once that settled: the keys show
        self._known: dict[str, tuple] = {}       # light id -> (what it was made of, its keys)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()

    # ---- the setting --------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("game_keys"))

    def chosen(self) -> list[str]:
        """The keys to light: WASD and what you added."""
        more = clean_more(self.settings.get("game_keys_more"))
        return list(BASE) + [k for n in more for k in MORE[n][1]]

    def color(self) -> RGB:
        try:
            value = clean_color(self.settings.get("game_keys_color"))
        except ValueError:      # (a hand-edited file)
            value = ""
        return hex_to_rgb(value) if value else WARM

    # ---- which lights ---------------------------------------------------------------------

    def leds(self, dev) -> dict[str, int]:
        """key_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, key_leds(dev))
        return hit[1]

    def keyboards(self, online: bool = True) -> list:
        """The lights that have the keys."""
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and self.leds(d)]

    def wanted(self) -> bool:
        """The watcher runs only while the setting is on and there is a keyboard to show it on."""
        return self.enabled() and bool(self.keyboards())

    # ---- what a frame gets ----------------------------------------------------------------

    def showing(self) -> bool:
        return self._on and self.enabled()

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The game keys of this light while a game is on, at this brightness (percent: the night limit
        is in it); None otherwise (nearly always: one look at a flag)."""
        if not self.showing():
            return None
        found = self.leds(dev)
        if not found:
            return None
        m = self.m
        st = m.states.get(dev.id)
        if m.is_locked(dev.id) or (st is not None and not st.on):     # (a light you leave alone, or that is off)
            return None
        lit = scale(self.color(), level / 100)
        out = {found[k]: lit for k in self.chosen() if k in found}
        return out or None

    # ---- the thread -----------------------------------------------------------------------

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the setting change."""
        if self._stop.is_set() or not self.wanted():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="gamekeys", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """The setting changed: start looking, or let the keys go."""
        self.sync()
        if not self.wanted():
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
                log.exception("game keys: a look failed")
            self._stop.wait(POLL)
        self.poll()         # (the keys go when it stops)

    def poll(self, now: float | None = None) -> None:
        """Look at whether a game is on once. The keys come after ON_CONNECTED or ON_SCREEN seconds and go
        OFF_AFTER seconds after the game; plain-color keyboards are sent their color again when that changes."""
        now = self.clock() if now is None else now
        before = self._on
        if self.wanted():
            kind = ""
            try:
                kind = (self._source or self.m.automations.playing)(now) or ""
            except Exception:       # (one odd answer from Windows or a game: no game this time)
                log.debug("game keys: no answer", exc_info=True)
            if bool(kind) != self._seen[0]:
                self._seen = (bool(kind), now, kind)
            elif kind:
                self._seen = (True, self._seen[1], kind)
            on_for = ON_SCREEN if self._seen[2] == "game" else ON_CONNECTED
            if now - self._seen[1] >= (on_for if self._seen[0] else OFF_AFTER):
                self._on = self._seen[0]
        else:
            self._seen, self._on = (False, now, ""), False
        if self._on != before:
            self.reapply()

    def reapply(self) -> None:
        """Keyboards that show a plain color aren't redrawn by themselves: send them their color again.
        Not the ones Glowstage hasn't driven this session, that run the keyboard's own lighting, or that
        you leave alone."""
        m = self.m
        with m.lock:
            for dev in self.keyboards():
                st = m.micmute.effective(dev.id, m.states.get(dev.id))      # (red, while this light shows the mute: micmute.py)
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and not st.pulses_plain and dev.id in m._applied \
                        and not m.is_locked(dev.id):
                    worker.submit(st, instant=True)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        return {"on": self.enabled(), "more": clean_more(self.settings.get("game_keys_more")),
                "color": self.settings.get("game_keys_color") or "",
                "keyboards": [{"id": d.id, "name": d.name} for d in self.keyboards()], "shown": self.showing()}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        boards = ", ".join(d.name for d in self.keyboards()) or "no keyboard it knows the keys of"
        return f"on ({boards})"
