"""Where the keys of a per-key keyboard are, for painting it by hand ("My keyboard").

A list of keys for a light: {"pixel", "label", "x", "y", "w", "h"}, the pixel being the key's place in
the frame the light is sent, the rest the picture of the board in key widths from its top left (x and y
are the top left corner of the key). The best source there is, for each kind of keyboard:
  - QMK keyboards (the MCHOSE GX87): the real LED positions of the layout (qmk_keyboard.LAYOUTS, they
    reach us as the fixture's "geometry"); each is named after the nearest key of keys.py, the table the
    Typing ripples use. A LED that is no key of that table (an extra light) is kept and named so.
  - OpenRGB keyboards that name their keys ("Key: A"): each named key sits where keys.py has it.
  - Razer keyboards (Chroma's 6 x 22 grid): each place of the grid is a known key, which sits where
    keys.py has it.
A key whose place isn't known (the number pad, say) is left out of the picture; it shows the color of
the keys that aren't painted. Lights that aren't one of these have no keys: no look is offered for them.

The painted colors live in the light's state (state.py: paint, paint_base) and are drawn by the look
"My keyboard" (effects.py)."""

from __future__ import annotations

import re

from . import keys as key_table

EFFECT = "my_keyboard"
MIN_KEYS = 5            # fewer named keys than this is no keyboard (a mouse that has a "Space" LED)
MATCH = 0.8             # a QMK LED is the key of keys.py when it sits within this many key widths of it

LABELS = {
    0x1B: "Esc", **{0x70 + i: f"F{i + 1}" for i in range(12)}, 0x2C: "Print Screen", 0x91: "Scroll Lock", 0x13: "Pause",
    0xC0: "`", **{0x31 + i: str(i + 1) for i in range(9)}, 0x30: "0", 0xBD: "-", 0xBB: "=", 0x08: "Backspace",
    0x2D: "Insert", 0x24: "Home", 0x21: "Page Up",
    0x09: "Tab", **{ord(c): c for c in "QWERTYUIOP"}, 0xDB: "[", 0xDD: "]", 0xDC: "\\", 0x2E: "Delete", 0x23: "End",
    0x22: "Page Down",
    0x14: "Caps Lock", **{ord(c): c for c in "ASDFGHJKL"}, 0xBA: ";", 0xDE: "'", 0x0D: "Enter",
    0xA0: "Left Shift", **{ord(c): c for c in "ZXCVBNM"}, 0xBC: ",", 0xBE: ".", 0xBF: "/", 0xA1: "Right Shift", 0x26: "Up",
    0xA2: "Left Ctrl", 0x5B: "Left Win", 0xA4: "Left Alt", 0x20: "Space", 0xA5: "Right Alt", 0x5C: "Right Win",
    0x5D: "Menu", 0xA3: "Right Ctrl", 0x25: "Left", 0x28: "Down", 0x27: "Right",
}
# (keys.py also has the extra key of an ISO keyboard, next to the left Shift: no board we know has it, so it has no name here.)

# The keys that are wider than one: in key widths (keys.py says where a key's middle is, not how wide).
WIDTHS = {0x08: 2.0, 0x09: 1.5, 0xDC: 1.5, 0x14: 1.75, 0x0D: 2.25, 0xA0: 2.25, 0xA1: 2.75,
          0xA2: 1.25, 0x5B: 1.25, 0xA4: 1.25, 0x20: 6.25, 0xA5: 1.25, 0x5C: 1.25, 0x5D: 1.25, 0xA3: 1.25}

# OpenRGB's names for the keys, the way "Key: Left Shift" says them (spaces and case don't matter).
_NAMES = {
    "escape": 0x1B, "esc": 0x1B, "printscreen": 0x2C, "printscr": 0x2C, "scrolllock": 0x91, "pausebreak": 0x13, "pause": 0x13,
    "backspace": 0x08, "insert": 0x2D, "home": 0x24, "pageup": 0x21, "tab": 0x09, "delete": 0x2E, "end": 0x23,
    "pagedown": 0x22, "capslock": 0x14, "enter": 0x0D, "return": 0x0D, "leftshift": 0xA0, "rightshift": 0xA1,
    "uparrow": 0x26, "up": 0x26, "downarrow": 0x28, "down": 0x28, "leftarrow": 0x25, "left": 0x25,
    "rightarrow": 0x27, "right": 0x27, "leftcontrol": 0xA2, "leftctrl": 0xA2, "rightcontrol": 0xA3, "rightctrl": 0xA3,
    "leftwindows": 0x5B, "leftwin": 0x5B, "leftsuper": 0x5B, "rightwindows": 0x5C, "rightwin": 0x5C, "rightsuper": 0x5C,
    "rightfn": 0x5C, "leftalt": 0xA4, "rightalt": 0xA5, "altgr": 0xA5, "space": 0x20, "menu": 0x5D,
    "minus": 0xBD, "equals": 0xBB, "equal": 0xBB, "leftbracket": 0xDB, "rightbracket": 0xDD, "backslash": 0xDC,
    "ansibackslash": 0xDC, "semicolon": 0xBA, "quote": 0xDE, "apostrophe": 0xDE, "backquote": 0xC0, "tilde": 0xC0,
    "grave": 0xC0, "comma": 0xBC, "period": 0xBE, "dot": 0xBE, "forwardslash": 0xBF, "slash": 0xBF,
    **{f"f{i + 1}": 0x70 + i for i in range(12)}, **{c.lower(): ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{str(i): 0x30 + i for i in range(10)},
}
_SYMBOLS = {"-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE, "`": 0xC0, ",": 0xBC,
            ".": 0xBE, "/": 0xBF}

# Razer's grid (row, column) of each key we know (the Chroma key table: a column for the macro keys, 14 for the main block,
# 15 to 17 for Insert and the arrows, 18 to 21 for the number pad, which is left out). The other key overlays use the same spots.
_RAZER_ROWS = {
    0: [(1, 0x1B), *[(3 + i, 0x70 + i) for i in range(12)], (15, 0x2C), (16, 0x91), (17, 0x13)],
    1: [(1, 0xC0), *[(2 + i, 0x31 + i) for i in range(9)], (11, 0x30), (12, 0xBD), (13, 0xBB), (14, 0x08),
        (15, 0x2D), (16, 0x24), (17, 0x21)],
    2: [(1, 0x09), *[(2 + i, ord(c)) for i, c in enumerate("QWERTYUIOP")], (12, 0xDB), (13, 0xDD), (14, 0xDC),
        (15, 0x2E), (16, 0x23), (17, 0x22)],
    3: [(1, 0x14), *[(2 + i, ord(c)) for i, c in enumerate("ASDFGHJKL")], (11, 0xBA), (12, 0xDE), (14, 0x0D)],
    4: [(1, 0xA0), *[(3 + i, ord(c)) for i, c in enumerate("ZXCVBNM")], (10, 0xBC), (11, 0xBE), (12, 0xBF),
        (14, 0xA1), (16, 0x26)],
    5: [(1, 0xA2), (2, 0x5B), (3, 0xA4), (7, 0x20), (11, 0xA5), (12, 0x5C), (13, 0x5D), (14, 0xA3), (15, 0x25),
        (16, 0x28), (17, 0x27)],
}
RAZER_KEYS = {(r, c): vk for r, row in _RAZER_ROWS.items() for c, vk in row}

GROUPS = (
    ("letters", "Letters", [ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]),
    ("numbers", "Numbers", [0x30 + i for i in range(10)]),
    ("fkeys", "F-keys", [0x70 + i for i in range(12)]),
    ("wasd", "WASD", [ord(c) for c in "WASD"]),
    ("arrows", "Arrows", [0x26, 0x28, 0x25, 0x27]),
    ("modifiers", "Modifiers", [0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C, 0x14, 0x09]),
)


# ---- from a key of keys.py to its place in the picture ----------------------------------------------

def _key(pixel: int, vk: int, label: str | None = None) -> dict:
    """A key of keys.py as it is drawn: its own place on a tenkeyless board, as wide as the board has it."""
    cx, cy = key_table.KEYS[vk]
    w = WIDTHS.get(vk, 1.0)
    return {"pixel": pixel, "label": label or LABELS[vk], "x": round(cx * key_table.WIDTH - w / 2, 3),
            "y": round(cy * key_table.HEIGHT - 0.5, 3), "w": w, "h": 1.0, "vk": vk}


def _name_to_vk(name: str) -> int | None:
    """"Key: Left Shift" -> the virtual key; None for anything that isn't a key we know the place of."""
    raw = re.sub(r"^\s*key\s*:\s*", "", str(name or "").lower()).strip()
    if raw in _SYMBOLS:
        return _SYMBOLS[raw]
    return _NAMES.get(re.sub(r"[^a-z0-9]", "", raw))


def _qmk(dev) -> list[dict]:
    """Each LED of the layout is the nearest key of keys.py (each key once, the nearest pairs first); a LED
    that no key is near is an extra light of the keyboard, drawn where it is."""
    geometry = (getattr(dev, "fixture", None) or {}).get("geometry")
    if not geometry or len(geometry) != dev.pixel_count:
        return []
    spots = [(gx * key_table.WIDTH, gy * key_table.HEIGHT) for gx, gy in geometry]
    pairs = sorted(
        (((x - key_table.KEYS[vk][0] * key_table.WIDTH) ** 2 + (y - key_table.KEYS[vk][1] * key_table.HEIGHT) ** 2) ** 0.5, i, vk)
        for i, (x, y) in enumerate(spots) for vk in LABELS if vk in key_table.KEYS)
    taken: dict[int, int] = {}          # pixel -> vk
    used: set[int] = set()
    for d, i, vk in pairs:
        if d > MATCH:
            break
        if i not in taken and vk not in used:
            taken[i] = vk
            used.add(vk)
    out, extra = [], 0
    for i, (x, y) in enumerate(spots):
        if i in taken:
            key = _key(i, taken[i])
            key["x"], key["y"] = round(max(0.0, x - key["w"] / 2), 3), round(y - 0.5, 3)     # (where the LED really is)
        else:
            extra += 1
            key = {"pixel": i, "label": f"Extra light {extra}", "x": round(max(0.0, x - 0.5), 3), "y": round(y - 0.5, 3),
                   "w": 1.0, "h": 1.0, "vk": None}
        out.append(key)
    return out


def _openrgb(dev) -> list[dict]:
    if getattr(dev, "zone_names", None):         # (a motherboard's headers aren't a keyboard)
        return []
    out, seen = [], set()
    for i, led in enumerate(getattr(getattr(dev, "_dev", None), "leds", None) or []):
        vk = _name_to_vk(getattr(led, "name", ""))
        if vk in LABELS and vk in key_table.KEYS and vk not in seen and i < dev.pixel_count:
            seen.add(vk)
            out.append(_key(i, vk))
    return out if len(out) >= MIN_KEYS else []


def _razer(dev) -> list[dict]:
    if getattr(dev, "type_id", "") != "keyboard" or (getattr(dev, "rows", 0), getattr(dev, "cols", 0)) != (6, 22):
        return []
    return [_key(c * 6 + r, vk, "Fn" if (r, c) == (5, 12) else None)       # (Chroma's key next to the right Alt is Fn)
            for (r, c), vk in RAZER_KEYS.items() if c * 6 + r < dev.pixel_count]


def _build(dev) -> list[dict]:
    if not getattr(dev, "pixel_count", 0):
        return []
    kind = getattr(dev, "kind", "")
    found = _qmk(dev) if kind == "qmk" else _openrgb(dev) if kind == "openrgb" else _razer(dev) if kind == "razer" else []
    return sorted(found, key=lambda k: (round(k["y"]), k["x"], k["pixel"]))     # (row by row: the order Tab walks them)


_made: dict[str, tuple[tuple, list[dict]]] = {}


def key_map(dev) -> list[dict]:
    """The keys of this light, row by row; [] for a light that isn't a keyboard we know the keys of. Kept
    until the light is made of something else (it is asked for every snapshot of the window)."""
    made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)), getattr(dev, "kind", ""))
    hit = _made.get(dev.id)
    if hit is None or hit[0] != made:
        hit = _made[dev.id] = (made, _build(dev))
    return hit[1]


def has_keys(dev) -> bool:
    return bool(key_map(dev))


def groups(keys: list[dict]) -> list[dict]:
    """The ready-made choices of keys: {"id", "name", "pixels"}, only those the keyboard has any key of."""
    out = []
    for gid, name, vks in GROUPS:
        pixels = [k["pixel"] for k in keys if k.get("vk") in vks]
        if pixels:
            out.append({"id": gid, "name": name, "pixels": pixels})
    return out


def describe(dev) -> dict:
    """What the painting window needs: the keys, the size of the picture and the groups."""
    keys = [{k: v for k, v in key.items() if k != "vk"} for key in key_map(dev)]
    return {"keys": keys, "groups": groups(key_map(dev)),
            "width": round(max((k["x"] + k["w"] for k in keys), default=0) + 0.0, 3),
            "height": round(max((k["y"] + k["h"] for k in keys), default=0) + 0.0, 3)}
