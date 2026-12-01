"""The desired lighting state of one device, as set from the UI, tray or a preset."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields

MODES = ("color", "effect", "native")
STILL_LOOKS = ("my_keyboard",)      # effects that are drawn but never move (on battery they stay as they are: battery.py)


@dataclass
class LightState:
    on: bool = True
    brightness: int = 100          # 0..100
    mode: str = "color"            # color | effect (synced app effect) | native (device's own effect)
    color: str = "#7c4dff"         # primary color
    color2: str = "#00e5ff"        # secondary color used by some effects
    effect: str = "rainbow"        # app effect id, see effects.EFFECTS
    speed: int = 50                # 1..100
    native: str | None = None      # device effect id (WLED fx index, Nanoleaf effect name, OpenRGB mode name)
    palette: int | None = None     # WLED palette index for native effects
    # Your own colors for the everyday looks (effects.py): 2 to 5 as #rrggbb, or none = the look's
    # own colors. (Not "palette": that name is the WLED palette above, already saved in configs.)
    my_colors: list = field(default_factory=list)
    # "Pulse with the music" (pulse.py): 0 = off, 1..100 = how far the light dips between beats.
    # Old states have none and load as off.
    pulse: int = 0
    # "My keyboard" (paintkeys.py): the colors painted on a per-key keyboard, by pixel: {"12": "#ff0000"},
    # and the color of every key that isn't painted. Old states have none and load as a plain dim white.
    paint: dict = field(default_factory=dict)
    paint_base: str = "#505050"
    # "Same as another light" (follow.py): the id of the light this one shows the look of, live. Old states
    # have none and load as nobody. It is kept while the light runs another look, so picking the look again
    # finds the same light; a light that is gone is a light that isn't there (the look shows a calm color).
    follow: str = ""

    @classmethod
    def from_dict(cls, data: dict | None) -> "LightState":
        known = {f.name for f in fields(cls)}
        state = cls(**{k: v for k, v in (data or {}).items() if k in known})
        return state.normalized()

    def to_dict(self) -> dict:
        return asdict(self)

    def patched(self, patch: dict) -> "LightState":
        data = self.to_dict()
        data.update({k: v for k, v in patch.items() if k in data})
        return LightState.from_dict(data)

    def normalized(self) -> "LightState":
        self.on = bool(self.on)
        self.brightness = int(max(0, min(100, int(self.brightness))))
        self.speed = int(max(1, min(100, int(self.speed))))
        if self.mode not in MODES:
            self.mode = "color"
        self.my_colors = clean_my_colors(self.my_colors)
        try:
            self.pulse = int(max(0, min(100, int(self.pulse))))
        except (TypeError, ValueError):     # (a damaged setting means off, it never stops a light from loading)
            self.pulse = 0
        self.paint = clean_paint(self.paint)
        self.paint_base = clean_paint_base(self.paint_base)
        self.follow = self.follow.strip()[:200] if isinstance(self.follow, str) else ""      # (a damaged setting means nobody)
        return self

    @property
    def moves(self) -> bool:
        """A look that moves by itself: an effect, a light's own effect, or a color that pulses with the music.
        A look that is drawn but holds still (the keys you painted: "my_keyboard") doesn't."""
        return self.on and ((self.mode == "effect" and self.effect not in STILL_LOOKS) or self.mode == "native" or self.pulse > 0)

    def plain(self) -> "LightState":
        """The same light as one steady color (its own color), for when moving looks pause (battery.py). Not moving: itself."""
        return self.patched({"mode": "color", "pulse": 0}) if self.moves else self

    @property
    def pulses_plain(self) -> bool:
        """A plain color that pulses with the music: it is streamed like an effect (engine.py)."""
        return self.on and self.mode == "color" and self.pulse > 0


MY_COLORS_MIN, MY_COLORS_MAX = 2, 5


def clean_my_colors(colors) -> list[str]:
    """Whatever a saved state holds, made safe: up to 5 different #rrggbb colors in lower case, or
    none when fewer than 2 are left (one color is the plain color, not a palette). A damaged
    setting never stops a light from loading, it just means "the look's own colors"."""
    if not isinstance(colors, (list, tuple)):
        return []
    out: list[str] = []
    for c in colors:
        c = str(c).strip().lower()
        if re.fullmatch(r"#[0-9a-f]{6}", c) and c not in out:
            out.append(c)
    return out[:MY_COLORS_MAX] if len(out) >= MY_COLORS_MIN else []


PAINT_BASE = "#505050"      # the color of a key nobody painted: a dim white
PAINT_MAX = 1024            # the most keys a painted look holds (a keyboard has about a hundred)


def clean_paint_base(value) -> str:
    """The color of the keys that aren't painted: #rrggbb in lower case, else the dim white."""
    value = str(value or "").strip().lower()
    return value if re.fullmatch(r"#[0-9a-f]{6}", value) else PAINT_BASE


def clean_paint(paint) -> dict[str, str]:
    """Whatever a saved state holds for the painted keys, made safe: {"pixel number": "#rrggbb"} with a
    whole pixel number from 0 up, the colors in lower case, in the order of the pixels. Anything else is
    dropped, and a damaged setting never stops a light from loading: it just means nothing is painted."""
    if not isinstance(paint, dict):
        return {}
    found: dict[int, str] = {}
    for key, color in paint.items():
        try:
            i = int(key) if not isinstance(key, bool) else -1
        except (TypeError, ValueError):
            continue
        color = str(color).strip().lower()
        if 0 <= i < PAINT_MAX and re.fullmatch(r"#[0-9a-f]{6}", color):
            found[i] = color
        if len(found) >= PAINT_MAX:
            break
    return {str(i): found[i] for i in sorted(found)}
