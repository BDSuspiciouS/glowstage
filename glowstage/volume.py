"""See the volume on your keyboard (Setup → App, "Show the volume on my keyboard").

Change the PC's volume, with the volume keys or wheel of a keyboard, a headset, the tray or any
program, and the number keys of a per-key keyboard show it for a moment: 1 to 0 fill up like a bar,
the last key lit only partly when the volume sits between two steps. Muted, the row turns red (orange with "Color-blind friendly signals" on, signals.py).
SHOW_FOR seconds after the last change the keys simply show the keyboard's own look again.

It is the volume of the default playback device as Windows has it: the master volume of its
IAudioEndpointVolume, the one the volume flyout shows. A small thread reads it a few times a
second, only while the setting is on. Glowstage never changes the volume; it only reads it.

The keys are found the way lockkeys.py finds Caps Lock (the same keyboards: MCHOSE GX87, Razer,
OpenRGB keyboards that name their keys), and are drawn the same way: on top of any look in every
frame, and for a keyboard that shows a plain color by sending it its color again (reapply).
Everything that touches Windows sits in `Speakers`; tests give `VolumeKeys` a stand-in.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time

from . import signals
from .colors import RGB, hex_to_rgb, scale
from .lockkeys import clean_color, find_leds
from .micmute import CONSOLE, RENDER, Endpoints, _method

log = logging.getLogger(__name__)

POLL = 0.15             # seconds between two looks at the volume
SHOW_FOR = 1.6          # ... and how long the keys show it after the last change
STEP = 0.004            # a change smaller than this is no change (a float that wobbles)
WHITE: RGB = (255, 255, 255)
MUTED: RGB = (255, 0, 0)
UNLIT = 0.12            # the keys above the volume glow this much, so the row reads as a bar
MUTED_LEVEL = 0.55      # ... and the row when the sound is muted

# The number row, in the order it fills: key -> (virtual key, OpenRGB names, Razer grid spot (row, column)).
ROW = "1234567890"
VKS = {k: 0x30 + int(k) for k in ROW}
NAMES = {k: (k,) for k in ROW}
SPOTS = {k: (1, 2 + i) for i, k in enumerate(ROW)}
MIN_KEYS = 8            # a keyboard needs most of the row to show a bar on it


def row_leds(dev) -> list[int]:
    """The pixels of this light's number keys, 1 to 0; [] when it doesn't have (most of) them."""
    found = find_leds(dev, VKS, NAMES, SPOTS)
    keys = [found[k] for k in ROW if k in found]
    return keys if len(keys) >= MIN_KEYS else []


def bar(level: float, muted: bool, keys: int, color: RGB, blind: bool = False) -> list[RGB]:
    """The colors of `keys` keys showing a volume of `level` (0..1), at full brightness. Every key
    is a tenth: the key the volume ends in is lit as far as it's filled. Muted: the row is red (orange
    with `blind`, "Color-blind friendly signals": red is hard to tell from a green row)."""
    if muted:
        return [scale(signals.pick("stop", True) if blind else MUTED, MUTED_LEVEL)] * keys
    filled = max(0.0, min(1.0, level)) * keys
    out = []
    for i in range(keys):
        part = max(0.0, min(1.0, filled - i))
        out.append(scale(color, UNLIT + (1 - UNLIT) * part))
    return out


# ---- Windows ---------------------------------------------------------------------------------

class Speakers(Endpoints):
    """The default playback device. read() raises OSError when anything fails (no device, no audio)."""

    FLOW = RENDER

    def level(self) -> float:
        with self._volume(CONSOLE) as vol:
            out = ctypes.c_float()
            _method(vol, 9, ctypes.POINTER(ctypes.c_float))(ctypes.byref(out))   # GetMasterVolumeLevelScalar
            return float(out.value)

    def read(self) -> tuple[float, bool]:
        return self.level(), self.get_mute(CONSOLE)


# ---- the keys --------------------------------------------------------------------------------

class VolumeKeys:
    def __init__(self, manager, speakers=None, clock=time.monotonic):
        self.m = manager
        self.speakers = speakers or Speakers()
        self.clock = clock
        self.level = 0.0                  # the volume last read (0..1)
        self.muted = False
        self.until = 0.0                  # the keys show it until then (clock)
        self._last: tuple[float, bool] | None = None    # the last reading (None: none yet)
        self._failing = False             # (the first failure is logged, not every one after it)
        self._known: dict[str, tuple] = {}       # light id -> (what it was made of, its keys)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._stop = threading.Event()

    # ---- the setting --------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("volume_keys"))

    def color(self) -> RGB:
        try:
            value = clean_color(self.settings.get("volume_color"))
        except ValueError:
            value = ""
        return hex_to_rgb(value) if value else WHITE

    # ---- which lights ---------------------------------------------------------------------

    def leds(self, dev) -> list[int]:
        """row_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, row_leds(dev))
        return hit[1]

    def keyboards(self, online: bool = True) -> list:
        """The lights that have the number row."""
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and self.leds(d)]

    def wanted(self) -> bool:
        return self.enabled() and bool(self.keyboards())

    # ---- what a frame gets ----------------------------------------------------------------

    def showing(self) -> bool:
        return self.clock() < self.until

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The number keys of this light while the volume is shown, at this brightness (percent);
        None otherwise (nearly always: one comparison)."""
        if not self.showing():
            return None
        keys = self.leds(dev)
        if not keys:
            return None
        f = level / 100
        return {at: scale(c, f) for at, c in zip(keys, bar(self.level, self.muted, len(keys), self.color(), signals.active(self.m)))}

    # ---- the thread -----------------------------------------------------------------------

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the setting change."""
        if self._stop.is_set():
            return
        if self.wanted():
            with self._guard:
                if self._thread is None or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._run, name="volumekeys", daemon=True)
                    self._thread.start()
        elif self.until:
            self._end()

    def changed(self) -> None:
        """The setting changed: start or stop, and show the volume once so you see where it shows."""
        self.sync()
        if not self.wanted():
            if self.until:
                self._end()
            return
        reading = self._read()
        if reading is not None:
            self._last = reading
            self._show(reading)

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
                log.exception("volume keys: reading the volume failed")
            self._stop.wait(POLL)
        self._last = None
        if self.until:
            self._end()

    def _read(self) -> tuple[float, bool] | None:
        try:
            level, muted = self.speakers.read()
            self._failing = False
            return max(0.0, min(1.0, float(level))), bool(muted)
        except Exception as e:
            if not self._failing:
                log.debug("Volume keys: %s", e)
            self._failing = True
            return None

    def poll(self) -> None:
        """Read the volume; show it when it changed, and let the keys go when it's been shown long enough.
        The first reading is only remembered: starting up is no change."""
        if not self.enabled():
            self._last = None
            if self.until:
                self._end()
            return
        reading = self._read()
        if reading is not None:
            last, self._last = self._last, reading
            if last is not None and (abs(reading[0] - last[0]) >= STEP or reading[1] != last[1]):
                self._show(reading)
                return
        if self.until and not self.showing():
            self._end()

    # ---- showing it -----------------------------------------------------------------------

    def _show(self, reading: tuple[float, bool]) -> None:
        self.level, self.muted = reading
        self.until = self.clock() + SHOW_FOR
        self.reapply()

    def _end(self) -> None:
        self.until = 0.0
        self.reapply()

    def reapply(self) -> None:
        """Keyboards that show a plain color aren't redrawn by themselves: send them their color again
        (effects are drawn every frame anyway). Not the ones Glowstage hasn't driven this session, or
        that run the keyboard's own lighting: they aren't ours to draw on."""
        m = self.m
        with m.lock:
            for dev in self.keyboards():
                st = m.micmute.effective(dev.id, m.states.get(dev.id))      # (red, while this light shows the mute: micmute.py)
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and not st.pulses_plain and dev.id in m._applied:
                    worker.submit(st, instant=True)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        return {"on": self.enabled(), "color": self.settings.get("volume_color") or "",
                "keyboards": [{"id": d.id, "name": d.name} for d in self.keyboards()],
                "level": round(self.level, 3), "muted": self.muted, "shown": self.showing()}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        boards = ", ".join(d.name for d in self.keyboards()) or "no keyboard it knows the number keys of"
        return f"on ({boards})"
