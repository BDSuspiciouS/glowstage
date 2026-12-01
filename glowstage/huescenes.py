"""Your Hue scenes as Glowstage presets (Presets → Import Hue scenes).

The scenes you made in the Hue app ("Relax", "Concentrate", your own) live on the bridge. This reads
them over the same local API v1 the Hue lights already use (plain requests to the bridge you paired,
nothing to the Hue cloud) and turns each one into a preset that sets only the lights the scene has.

What the bridge gives (GET /scenes, then GET /scenes/<id> for one scene's "lightstates"):
  scene: {"name", "type": "LightScene" | "GroupScene", "group": "<room or zone id>", "recycle": bool, ...}
  lightstates: {"<light id>": {"on", "bri" 1..254, and "xy" or "ct" (mirek) or "hue"+"sat"}}
A scene the bridge may delete by itself ("recycle") is a temporary one the app made for a moment, not
one of yours: it isn't listed.

How a light's state becomes a Glowstage look:
  - on / off stays as it is (a light the scene switches off is part of the scene);
  - brightness is "bri" as a share of 254, never lower than 1 for a light that is on;
  - a color given as xy keeps its xy (the same math the Hue lights use to read and send colors);
  - a white (a "ct" in mirek, or an xy on the curve of the colors of heat) is stored as the white it
    is, so the "real white" path sends it as a color temperature again to a light with white LEDs
    (colors.white_point, devices/base.py white_for) instead of an RGB mix;
  - "hue" and "sat" (older scenes) become the color they name; a light with no color just dims.
A light the scene has that Glowstage doesn't (never added, or hidden) is skipped and said so.
"""

from __future__ import annotations

import colorsys
import http.client
import logging
import time
from typing import Callable

from .colors import kelvin_to_rgb, rgb_to_hex, white_point
from .devices.hub import NotPairedError
from .devices.hue import HueBridge, HueLight, xy_to_rgb
from .devices.net import HttpError
from .state import LightState

log = logging.getLogger(__name__)

NAME_MOST = 40                  # a preset name is 40 letters at most (presetcode.NAME_LENGTH, the name field)
MAX_SCENES = 150                # more than this on one bridge is far past what anyone has: the first ones are listed
MAX_LIGHTS = 80                 # lights in one scene (the app's own limit is 50 per room)
BUDGET = 10.0                   # seconds in all for one look at a bridge (the window waits 15)
ASK = 3.0                       # seconds for one request to the bridge

FAILS = (HttpError, OSError, RuntimeError, http.client.HTTPException)   # (a bridge that can't be reached or answers badly)

NOT_PAIRED = "Pair the Hue bridge first: Setup, then Bridges and hubs."
NO_BRIDGE = "There's no Hue bridge yet. Add and pair it in Setup first."
UNDERSTOOD = "The Hue bridge sent an answer Glowstage doesn't understand."


# ---- colors ----------------------------------------------------------------------------------------

def _true_rgb(x: float, y: float) -> tuple[int, int, int]:
    """The color an xy point really is on a screen (sRGB), brightest channel at 255. Only for telling
    whether it is a white: the color the light is given back is xy_to_rgb's (the Hue lights' own math)."""
    big_x, big_z = x / y, (1 - x - y) / y
    lin = (3.2406 * big_x - 1.5372 - 0.4986 * big_z,
           -0.9689 * big_x + 1.8758 + 0.0415 * big_z,
           0.0557 * big_x - 0.2040 + 1.0570 * big_z)
    top = max(lin) or 1.0
    enc = []
    for c in lin:
        c = max(0.0, c / top)
        enc.append(round(255 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055)))
    return tuple(enc)  # type: ignore[return-value]


def hex_for_white(kelvin: float) -> str:
    """The color that comes out as this white when it is sent to a light with white LEDs. A plain
    black-body color is a little off in what white_point reads back from it, so the closest of a few
    neighbors is taken: a 2700 K scene stays 2700 K, not 2570."""
    kelvin = max(1000.0, min(40000.0, kelvin))
    best, best_off = kelvin_to_rgb(kelvin), float("inf")
    for t in range(int(kelvin) - 400, int(kelvin) + 401, 10):
        rgb = kelvin_to_rgb(max(1000, t))
        wp = white_point(rgb)
        if wp is not None and abs(wp[0] - kelvin) < best_off:
            best, best_off = rgb, abs(wp[0] - kelvin)
    return rgb_to_hex(best)


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def color_of(st: dict) -> str | None:
    """The color a light's scene state names, as #rrggbb (a white stays a white); None when it names none."""
    xy = st.get("xy")
    if isinstance(xy, (list, tuple)) and len(xy) == 2:
        x, y = _number(xy[0]), _number(xy[1])
        if x is not None and y is not None and 0 <= x <= 1 and 0 < y <= 1 and x + y <= 1:
            wp = white_point(_true_rgb(x, y))
            if wp is not None:
                return hex_for_white(wp[0])
            return rgb_to_hex(xy_to_rgb(x, y))
    ct = _number(st.get("ct"))
    if ct is not None and ct > 0:
        return hex_for_white(1_000_000 / max(153.0, min(500.0, ct)))
    hue, sat = _number(st.get("hue")), _number(st.get("sat"))
    if hue is not None and sat is not None:
        r, g, b = colorsys.hsv_to_rgb((hue % 65536) / 65535, max(0.0, min(1.0, sat / 254)), 1.0)
        return rgb_to_hex((round(r * 255), round(g * 255), round(b * 255)))
    return None


def look_of(st) -> dict | None:
    """One light's state in a scene as a Glowstage look (a LightState as a dict); None when it isn't one."""
    if not isinstance(st, dict):
        return None
    bri = _number(st.get("bri"))
    on = st.get("on")
    on = True if on is None else bool(on)
    brightness = 100 if bri is None else max(1, min(100, round(bri / 2.54)))
    color = color_of(st) or "#ffffff"
    return LightState(on=on, brightness=brightness, mode="color", color=color).normalized().to_dict()


# ---- names -----------------------------------------------------------------------------------------

def preset_name(scene: str, room: str) -> str:
    """"Relax (Living room)": the scene's name and where it is, in 40 letters at most (the longer part gives way)."""
    scene, room = " ".join(str(scene or "").split()), " ".join(str(room or "").split())
    scene = scene or "Hue scene"
    if not room:
        return scene[:NAME_MOST].strip()
    while len(scene) + len(room) + 3 > NAME_MOST and (len(scene) > 6 or len(room) > 6):
        if len(scene) >= len(room) and len(scene) > 6:
            scene = scene[:-1].rstrip()
        else:
            room = room[:-1].rstrip()
    return f"{scene} ({room})"[:NAME_MOST].strip()


# ---- reading a bridge ----------------------------------------------------------------------------------

def _ask(bridge: HueBridge, path: str):
    """One GET to the bridge, with the failures that mean "this part is missing" left to the caller."""
    return bridge.request("GET", path, timeout=ASK)


def read(bridge: HueBridge, here: Callable[[str], bool], budget: float = BUDGET) -> dict:
    """The scenes of one paired bridge, ready to import: {"scenes": [...], "unreadable": n, "more": bool}.
    Each scene: id (the bridge's), name, room, kind ("Room", "Zone" or ""), states {Glowstage light id:
    look}, skipped [names of the scene's lights Glowstage doesn't have]. `here(dev_id)` says whether
    Glowstage has that light (added and not hidden). Raises NotPairedError, or a plain error when the
    bridge can't be reached or answers nonsense."""
    if not bridge.paired:
        raise NotPairedError(NOT_PAIRED)
    started = time.monotonic()
    try:
        listed = _ask(bridge, "scenes")
    except HttpError as e:
        raise RuntimeError(f"The Hue bridge said no ({e})") from None
    except (OSError, http.client.HTTPException):
        raise RuntimeError(f"Couldn't reach the Hue bridge at {bridge.host}. Check that it's on and on the same network.") from None
    if not isinstance(listed, dict):
        raise RuntimeError(UNDERSTOOD)
    late = time.monotonic() - started >= budget       # (no time left: the names of rooms and lights are not worth another wait)
    groups = {} if late else _quietly(bridge, "groups")
    names = {} if late else {str(lid): str(info.get("name") or "") for lid, info in (_quietly(bridge, "lights") or {}).items()
                             if isinstance(info, dict)}
    by_light = {str(d.light_id): d for d in bridge.devices.values() if isinstance(d, HueLight)}

    mine = sorted(((str(sid), s) for sid, s in listed.items()
                   if isinstance(s, dict) and not s.get("recycle") and str(s.get("name") or "").strip()),
                  key=lambda it: (str(it[1].get("name")).lower(), it[0]))
    out, unreadable, more = [], 0, len(mine) > MAX_SCENES
    for sid, scene in mine[:MAX_SCENES]:
        if time.monotonic() - started >= budget:
            more = True
            break
        try:
            full = _ask(bridge, f"scenes/{sid}")
        except NotPairedError:
            raise
        except FAILS:
            unreadable += 1
            continue
        states = full.get("lightstates") if isinstance(full, dict) else None
        if not isinstance(states, dict):
            unreadable += 1
            continue
        group = groups.get(str(scene.get("group"))) if isinstance(groups, dict) and scene.get("group") is not None else None
        group = group if isinstance(group, dict) else {}
        looks, skipped = {}, []
        for lid, st in list(states.items())[:MAX_LIGHTS]:
            light, look = by_light.get(str(lid)), look_of(st)
            if look is None:
                continue
            if light is None or not here(light.id):
                skipped.append(names.get(str(lid)) or f"Light {lid}")
            else:
                looks[light.id] = look
        out.append({"id": sid, "name": str(scene.get("name")).strip(), "room": str(group.get("name") or "").strip(),
                    "kind": str(group.get("type") or "") if group.get("type") in ("Room", "Zone") else "",
                    "states": looks, "skipped": skipped})
    return {"scenes": out, "unreadable": unreadable, "more": more}


def _quietly(bridge: HueBridge, path: str):
    """A part that only adds names: when it can't be read the scenes are still listed, without it."""
    try:
        data = _ask(bridge, path)
    except NotPairedError:
        raise
    except FAILS:
        return {}
    return data if isinstance(data, dict) else {}


# ---- what the window shows -----------------------------------------------------------------------------------

def strip(looks: dict) -> list[str]:
    """Up to five different colors of the lights a scene turns on, for its small preview."""
    colors: list[str] = []
    for look in looks.values():
        if look["on"] and look["color"] not in colors:
            colors.append(look["color"])
    return colors[:5]


def listing(manager) -> tuple[dict, dict]:
    """The scenes of every paired Hue bridge: (what the window shows, {scene id: what to import}).
    The ids are "<bridge>|<scene>". Raises a plain error when there's no bridge, none is paired,
    or (when no bridge answered) the first bridge's own trouble."""
    bridges = [h for h in list(manager.hubs.values()) if isinstance(h, HueBridge)]
    if not bridges:
        raise ValueError(NO_BRIDGE)
    paired = [b for b in bridges if b.paired]
    if not paired:
        raise ValueError(NOT_PAIRED)
    with manager.lock:
        shown = set(manager.visible_ids())
    taken: set[str] = set()
    rows, keep, problems, first = [], {}, [], None
    deadline = time.monotonic() + BUDGET       # (one budget for all the bridges together: the window waits 15 seconds for the whole list)
    for n, bridge in enumerate(paired):
        left = deadline - time.monotonic()
        if n and left <= 0:
            problems.append(f"{bridge.name}: not listed, the time ran out. Open the list again")
            continue
        try:
            got = read(bridge, shown.__contains__, max(0.0, left))
        except (NotPairedError, RuntimeError, ValueError) as e:
            first = first or e
            problems.append(f"{bridge.name}: {e}")
            continue
        if got["unreadable"]:
            problems.append(f"{bridge.name}: {got['unreadable']} scene{'s' if got['unreadable'] != 1 else ''} couldn't be read")
        if got["more"]:
            problems.append(f"{bridge.name}: only the first {len(got['scenes'])} scenes are listed")
        for s in got["scenes"]:
            wanted = preset_name(s["name"], s["room"])
            name = manager.unique_preset_name(wanted, taken)
            taken.add(name)
            sid = f"{bridge.id}|{s['id']}"
            keep[sid] = {"id": sid, "wanted": wanted, "states": s["states"]}
            rows.append({"id": sid, "name": s["name"], "room": s["room"], "kind": s["kind"],
                         "bridge": bridge.name if len(paired) > 1 else "",
                         "preset": name, "renamed": name != wanted,
                         "colors": strip(s["states"]), "lights": len(s["states"]),
                         "off": bool(s["states"]) and not any(v["on"] for v in s["states"].values()),
                         "skipped": s["skipped"]})
    if not rows and first is not None and len(problems) == len(paired):
        raise ValueError(str(first))
    return {"scenes": rows, "problems": problems}, keep


def check_ids(ids, known: dict) -> list[str]:
    """The ids the window sent, each one from the list it was just shown (no other, none twice)."""
    if not isinstance(ids, list) or not ids:
        raise ValueError("Tick at least one scene")
    if len(ids) > MAX_SCENES * 4 or not all(isinstance(i, str) for i in ids):
        raise ValueError("Those scenes aren't in the list any more. Open the list again.")
    ids = list(dict.fromkeys(ids))
    if any(i not in known for i in ids):
        raise ValueError("Those scenes aren't in the list any more. Open the list again.")
    if any(not known[i]["states"] for i in ids):
        raise ValueError("A scene you ticked has none of the lights Glowstage has")
    return ids
