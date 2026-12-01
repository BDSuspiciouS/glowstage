"""Common interface for every kind of light the app controls."""

from __future__ import annotations

import functools
import threading

from ..colors import RGB, hex_to_rgb, scale, white_point
from ..state import LightState


# "How lights change" (Setup → Lights): the seconds a new look takes, on every light that can glide
# (the local ones step through it themselves, manager.DeviceWorker; the others are told: WLED's tt,
# Hue's transitiontime, LIFX's duration, Home Assistant's transition, Nanoleaf's duration).
GLIDES = {"instant": 0.0, "smooth": 0.35, "slow": 2.0}

WARMTH_RANGE = 50        # the white balance slider goes from -50 (cooler) to +50 (warmer)
MAX_FLOOR = 20           # "brightness at 100%" can't go below this (percent)
KEEP_MIN = 0.4           # white balance never takes a channel below 40% of what it was
COLOR_ORDERS = ("RGB", "RBG", "GRB", "GBR", "BRG", "BGR")   # RGB: as it comes (the default)

# Held only for the swap of Device.online, nothing is done under it: not the device's own lock, which is
# held for as long as a send to the light takes (a thread that finds the light gone must not wait for that).
_ONLINE_LOCK = threading.Lock()


def order_swap(order: str = "RGB") -> tuple[int, int, int] | None:
    """For a light whose red, green and blue are wired in another order: which of Glowstage's
    (r, g, b) goes into each of the three values it is sent. None for RGB, so that nothing is done.

    The name is the order the LIGHT uses, the way WLED, FastLED and most controller apps name it:
    a "GRB" strip takes its green first, then red, then blue. So to show red on it, Glowstage must
    send (0, 255, 0): the first value is the green one. Value i of what is sent is the channel
    that the letter at position i names, so GRB gives (g, r, b) and BRG gives (b, r, g)."""
    order = str(order).upper()
    if order not in COLOR_ORDERS:
        raise ValueError(f"'{order}' isn't a color order")
    if order == "RGB":
        return None
    return tuple("RGB".index(c) for c in order)


def balance_gains(warmth: int = 0, top: int = 100) -> tuple[float, float, float] | None:
    """How much of red, green and blue a light gets so that it matches the others, or None when
    nothing needs correcting. Warmer takes blue (and a little green) out, cooler takes red (and a
    little green) out; `top` is what full brightness means for this light (percent). Kept gentle:
    the white balance alone never takes a channel below KEEP_MIN."""
    t = max(-WARMTH_RANGE, min(WARMTH_RANGE, int(warmth))) / WARMTH_RANGE
    top = max(MAX_FLOOR, min(100, int(top))) / 100
    if t == 0 and top == 1:
        return None
    r = g = b = 1.0
    if t > 0:
        b, g = 1 - 0.5 * t, 1 - 0.15 * t
    elif t < 0:
        r, g = 1 + 0.5 * t, 1 + 0.15 * t
    return tuple(max(KEEP_MIN, c) * top for c in (r, g, b))


@functools.lru_cache(maxsize=64)
def _gain_table(gain: float) -> tuple[int, ...]:
    """What each of the 256 levels becomes with this much of the channel (balanced_frame)."""
    return tuple(min(255, int(i * gain + 0.5)) for i in range(256))


class Device:
    kind = "generic"
    group = "room"               # "pc" or "room", used to group devices in the UI
    hardware_brightness = False  # True when the device applies brightness itself to streamed frames
    max_fps = 30
    fades = False                # True: a new color glides in (local, quick lights; manager.DeviceWorker)
    fixture: dict | None = None  # its shape, for the light show: {"ring": 8} fans, {"geometry": [...]} keys
    gains: tuple[float, float, float] | None = None   # the light's balance (set_balance); None: as it comes
    swap: tuple[int, int, int] | None = None          # its color order (order_swap); None: RGB, as it comes
    cap: int | None = None       # the night limit (night.py): no brightness above this now; None: none. 0: switched off (battery.py)
    plain_only = False           # True: a moving look shows as its plain color (on battery: battery.py); the state itself is untouched
    glide = 0.35                 # seconds a new color, brightness or on/off takes ("How lights change", GLIDES)
    moment = 0.35                # ... for the change being applied now: 0 for a drag or a flash (DeviceWorker sets it)
    overlay = None               # (light, brightness %) -> {pixel: color} | None: keys to light on top of a plain color (lockkeys.py; the manager sets it)
    on_drop = None               # (light) -> None: told when it stops answering after it did (drops.py; the manager sets it)
    white_range: tuple[int, int] | None = None   # the color temperatures (kelvin) its white LEDs make, e.g. (2200, 6500); None: no white LEDs, or not known. The driver sets it from what the light reports
    use_white = True             # "Use the white LEDs of lights that have them" (Setup → Lights; the manager sets it): a white goes to the white LEDs, any other color stays RGB
    _online = False

    def __init__(self, dev_id: str, name: str):
        self.id = dev_id
        self.name = name
        self.online = False
        self.error: str | None = None
        self.pixel_count = 0
        self.streaming = False
        self.lock = threading.RLock()

    @property
    def online(self) -> bool:
        return self._online

    @online.setter
    def online(self, value: bool) -> None:
        """The one place that tells a light stopped answering: from answering to not answering counts
        once as a drop (drops.py), however often it is then marked offline again or retried."""
        with _ONLINE_LOCK:      # (the swap is one step: two threads marking one light offline at once count one drop)
            was, self._online = self._online, bool(value)
        if was and not self._online and self.on_drop is not None:
            try:
                self.on_drop(self)
            except Exception:
                pass            # (counting never gets in the way of a light going offline)

    # ---- balance: what the light is sent, so that it looks like the others -------------------

    def set_balance(self, warmth: int = 0, top: int = 100, order: str = "RGB") -> None:
        self.gains = balance_gains(warmth, top)
        self.swap = order_swap(order)

    def balanced(self, rgb: RGB) -> RGB:
        """One color, corrected for this light. Exactly the same color when the light isn't balanced."""
        g = self.gains
        if g is not None:
            rgb = (min(255, int(rgb[0] * g[0] + 0.5)), min(255, int(rgb[1] * g[1] + 0.5)), min(255, int(rgb[2] * g[2] + 0.5)))
        # The color order is the very last step: it only moves values around.
        s = self.swap
        return rgb if s is None else (rgb[s[0]], rgb[s[1]], rgb[s[2]])

    def balanced_frame(self, colors: list[RGB]) -> list[RGB]:
        """A whole frame, corrected. The very same list when the light isn't balanced (nearly always)."""
        g = self.gains
        if g is not None:
            gr, gg, gb = g
            tr, tg, tb = _gain_table(gr), _gain_table(gg), _gain_table(gb)
            try:    # (a table of the 256 levels: the same numbers as the sum below, without the sums)
                colors = [(tr[r], tg[gc], tb[b]) if r >= 0 and gc >= 0 and b >= 0
                          else (min(255, int(r * gr + 0.5)), min(255, int(gc * gg + 0.5)), min(255, int(b * gb + 0.5)))
                          for r, gc, b in colors]
            except (TypeError, IndexError, ValueError):     # (a color that isn't three whole numbers from 0 to 255 goes the long way)
                colors = [(min(255, int(r * gr + 0.5)), min(255, int(gc * gg + 0.5)), min(255, int(b * gb + 0.5))) for r, gc, b in colors]
        # The color order is the very last step: it only moves values around.
        s = self.swap
        if s is None:
            return colors
        i, j, k = s
        return [(c[i], c[j], c[k]) for c in colors]

    # ---- real white: a white is made by the white LEDs, not mixed from red, green and blue ------

    # How far past the ends of its range a white may be and still go to the white LEDs, as a share: a 1800 K
    # amber on a light that starts at 2200 K is an orange to show in RGB, a 2000 K white is a candle to show at 2200 K.
    WHITE_SLACK = 0.12

    def white_for(self, rgb: RGB, slack: bool = True) -> int | None:
        """The color temperature (kelvin, within this light's range) for a plain color that is a white,
        when this light has white LEDs and the setting allows it; None to send the color as RGB as
        before. Only for plain colors (show_color): the frames of an effect always go as RGB.
        `slack` False: a white past the ends of the range is clamped to them instead of left to RGB
        (for a light that has no RGB to fall back on)."""
        rng = self.white_range
        if not rng or not self.use_white:
            return None
        wp = white_point(rgb)
        if wp is None:
            return None
        lo, hi = rng
        if slack and (wp[0] < lo * (1 - self.WHITE_SLACK) or wp[0] > hi * (1 + self.WHITE_SLACK)):
            return None
        return max(lo, min(hi, wp[0]))

    # ---- implemented by subclasses -------------------------------------------------

    def connect(self) -> None:
        """Fetch device info. Raise on failure."""

    def show_color(self, rgb: RGB, state: LightState) -> None:
        raise NotImplementedError

    def power_off(self) -> None:
        raise NotImplementedError

    def begin_stream(self, state: LightState) -> None:
        """Prepare the device to receive frames from the effect engine."""

    def send_frame(self, colors: list[RGB]) -> None:
        raise NotImplementedError

    def end_stream(self) -> None:
        """Hand control back from the effect engine."""

    def show_native(self, state: LightState) -> None:
        raise NotImplementedError

    def native_effects(self) -> list[dict]:
        return []

    def palettes(self) -> list[dict]:
        return []

    def extra_info(self) -> dict:
        return {}

    def read_state(self) -> dict | None:
        """The device's current state (as a LightState patch), used when the app has none saved."""
        return None

    # ---- shared ----------------------------------------------------------------------

    def apply(self, state: LightState) -> None:
        """Apply a full desired state. Runs on the device's worker thread."""
        if self.cap == 0 and state.on:
            state = state.patched({"on": False})        # (a ceiling of nothing is off: the PC's lights on battery, battery.py)
        if self.plain_only:
            state = state.plain()                       # (moving looks paused: battery.py)
        if self.cap is not None and state.on and state.brightness > self.cap:
            state = state.patched({"brightness": self.cap})     # (the night limit: night.py)
        with self.lock:
            if not state.on:
                self._stop_stream()
                self.power_off()
            elif state.mode == "effect" or (state.pulses_plain and self.pixel_count):   # (a pulsing plain color is streamed: engine.py)
                self.begin_stream(state)
                self.streaming = True
            else:
                self._stop_stream()
                if state.mode == "native" and state.native is not None and self.native_effects():
                    self.show_native(state)
                else:
                    self.show_plain(self.balanced(hex_to_rgb(state.color)), state)

    def show_plain(self, rgb: RGB, state: LightState, level: int | None = None) -> None:
        """A plain color, already balanced. A light that has keys to show on top of it (the Caps Lock
        of a per-key keyboard, lockkeys.py) gets one frame with the color and those keys instead of the
        one color on all of it: a keyboard showing a plain color isn't streaming, so this is the way
        in. `level`: the brightness the keys get (the brightness of `state` unless told otherwise)."""
        paint = self.overlay(self, state.brightness if level is None else level) if self.overlay else None
        if not paint or not self.pixel_count:
            return self.show_color(rgb, state)
        frame = [scale(rgb, state.brightness / 100)] * self.pixel_count
        for i, lit in paint.items():
            if i < len(frame):
                frame[i] = self.balanced(lit)
        self.begin_stream(state)
        self.send_frame(frame)

    def _stop_stream(self) -> None:
        if self.streaming:
            self.streaming = False
            self.end_stream()

    def desk_item(self) -> str:
        """What sort of thing on the desk this is ("KEYBOARD", "MOUSEMAT", "MOUSE", "HEADSET_STAND",
        "HEADSET", "KEYPAD"), for where it stands on the stage; "" for anything else."""
        return ""

    def describe(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "group": self.group,
            "name": self.name,
            "online": self.online,
            "error": self.error,
            "pixels": self.pixel_count,
            "hasNative": bool(self.native_effects()),
            **self.extra_info(),
        }
