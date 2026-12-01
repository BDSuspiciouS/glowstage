"""A preset as a short text code, to share on Reddit or Discord and paste into another Glowstage.

"GLOWSTAGE1:" + base64url(zlib(json)), no padding. The json is {"v": 1, "name": ..., "groups":
{"pc": [run, ...], "room": [run, ...]}}. Lights differ between PCs, so a code never names a light:
each group lists the looks of its lights from left to right on the stage, identical neighbours
merged into one run with a weight (five equal strips are one run of weight 5). A run holds only
what is worth saying, so the code stays short:

    c  color "#rrggbb"       c2  second color (effects)      fx  effect id (its presence means an effect)
    s  speed 1-100 (50)      b   brightness 0-100 (100)      off 1 when the light is off      w  weight (1)

Only these look fields travel. Not the device's own effect or palette (they exist on one device
only: a light running one is shared as its plain color), and nothing personal: no names, ids,
addresses. Whatever a code holds that this version doesn't know is ignored, so a code from a newer
Glowstage still opens.

Putting a code on lights is place(): per group the lights, sorted by where they stand, take the
runs spread over their weights, the way a picture's colors are spread over the stage."""

from __future__ import annotations

import base64
import json
import re
import zlib

from . import follow, paintkeys
from .effects import EFFECTS
from .state import LightState

PREFIX = "GLOWSTAGE1:"
VERSION = 1
GROUPS = ("pc", "room")
MAX_DECODED = 4096          # bytes of json: a real preset is a few hundred
MAX_CODE = 8000             # characters pasted: more than that is not a code, whatever it says
MAX_RUNS = 32               # looks in one group
MAX_WEIGHT = 500            # lights in one run (a group has a handful, not hundreds)
NAME_LENGTH = 40
BAD_CODE = "That isn't a Glowstage preset code"

_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
_EFFECT_ID = re.compile(r"[a-z0-9_]{1,40}\Z")
_FOUND = re.compile(r"GLOWSTAGE1:[A-Za-z0-9_-]+")


PERSONAL = {paintkeys.EFFECT, follow.EFFECT}     # looks that are about one keyboard's keys, or another of your lights: shared as the light's plain color

class PresetCodeError(ValueError):
    """The code can't be used: the message is meant to be shown as it is."""


# ---- making a code -------------------------------------------------------------------------------

def _run(state: dict) -> dict:
    """One light's look as a run: only the look fields, defaults left out."""
    s = LightState.from_dict(state)
    run: dict = {}
    if s.mode == "effect" and s.effect in EFFECTS and s.effect not in PERSONAL:
        run.update(fx=s.effect, c=s.color.lower(), c2=s.color2.lower())
        if s.my_colors:
            run["mc"] = [c.lower() for c in s.my_colors]   # (the look in your own colors: "My colors")
    else:                       # (a color, or a device's own effect: that one only exists there, so its color)
        run["c"] = s.color.lower()
    if not s.on:
        run["off"] = 1
    if s.speed != 50 and "fx" in run:
        run["s"] = s.speed
    if s.brightness != 100:
        run["b"] = s.brightness
    return run


def build(name: str, groups: dict[str, list[dict]]) -> dict:
    """The json of a code. groups: {"pc": [state of each light, left to right], "room": [...]}."""
    out: dict[str, list[dict]] = {}
    for key in GROUPS:
        runs: list[dict] = []
        for state in groups.get(key) or []:
            run = _run(state)
            if runs and {k: v for k, v in runs[-1].items() if k != "w"} == run:
                runs[-1]["w"] = runs[-1].get("w", 1) + 1
            else:
                runs.append(run)
        if runs:
            out[key] = runs
    return {"v": VERSION, "name": clean_name(name), "groups": out}


def encode(name: str, groups: dict[str, list[dict]]) -> str:
    data = json.dumps(build(name, groups), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return PREFIX + base64.urlsafe_b64encode(zlib.compress(data, 9)).decode("ascii").rstrip("=")


# ---- reading a code ------------------------------------------------------------------------------

def clean_name(name) -> str:
    text = "".join(ch for ch in str(name or "") if ch.isprintable()).strip()
    return text[:NAME_LENGTH].strip()


def _int(value, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise PresetCodeError(BAD_CODE)
    return value


def _color(value) -> str:
    if not isinstance(value, str) or not _HEX.match(value):
        raise PresetCodeError(BAD_CODE)
    return value.lower()


def _my_colors(raw) -> list[str]:
    """A look's own colors from a code: 2 to 5 colors, or none (anything else: none)."""
    if not isinstance(raw, list) or not 2 <= len(raw) <= 5:
        return []
    return [_color(c) for c in raw]


def _read_run(raw) -> dict:
    """One run, checked and complete: {w, off, mode, color, color2, effect, speed, brightness,
    known} (known: False when its effect isn't in this Glowstage and it shows its color instead)."""
    if not isinstance(raw, dict):
        raise PresetCodeError(BAD_CODE)
    default = LightState()
    fx = raw.get("fx")
    if fx is not None and (not isinstance(fx, str) or not _EFFECT_ID.match(fx)):
        raise PresetCodeError(BAD_CODE)
    known = fx in EFFECTS and fx not in PERSONAL
    return {
        "w": _int(raw.get("w", 1), 1, MAX_WEIGHT),
        "off": bool(_int(raw.get("off", 0), 0, 1)),
        "mode": "effect" if known else "color",
        "color": _color(raw.get("c", default.color)),
        "color2": _color(raw.get("c2", default.color2)),
        "effect": fx if known else None,
        "my_colors": _my_colors(raw.get("mc")) if known else [],
        "speed": _int(raw.get("s", default.speed), 1, 100),
        "brightness": _int(raw.get("b", default.brightness), 0, 100),
        "known": fx is None or known,
    }


def decode(code) -> dict:
    """A code read and checked: {"name", "groups": {"pc": [run, ...], ...}}. PresetCodeError with a
    plain message for anything that is not a good code (the size is checked while it unpacks, so a
    small code can't unpack into something huge)."""
    if not isinstance(code, str) or len(code) > MAX_CODE:
        raise PresetCodeError(BAD_CODE)
    found = _FOUND.search(code)         # (pasted with a line of chat around it, or in quotes: fine)
    if not found:
        raise PresetCodeError(BAD_CODE)
    body = found.group(0)[len(PREFIX):]
    try:
        packed = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        unpacker = zlib.decompressobj()
        raw = unpacker.decompress(packed, MAX_DECODED + 1)
        if len(raw) > MAX_DECODED or unpacker.unconsumed_tail or not unpacker.eof:
            raise PresetCodeError(BAD_CODE)
        data = json.loads(raw.decode("utf-8"))
    except PresetCodeError:
        raise
    except Exception:
        raise PresetCodeError(BAD_CODE) from None
    if not isinstance(data, dict) or isinstance(data.get("v"), bool) or not isinstance(data.get("v"), int):
        raise PresetCodeError(BAD_CODE)
    if data["v"] > VERSION:
        raise PresetCodeError("That code is from a newer Glowstage: update Glowstage to add it")
    if data["v"] < 1 or not isinstance(data.get("groups"), dict):
        raise PresetCodeError(BAD_CODE)
    name = data.get("name", "")
    if not isinstance(name, str):
        raise PresetCodeError(BAD_CODE)
    groups: dict[str, list[dict]] = {}
    for key in GROUPS:
        runs = data["groups"].get(key)
        if runs is None:
            continue
        if not isinstance(runs, list) or not 0 < len(runs) <= MAX_RUNS:
            raise PresetCodeError(BAD_CODE)
        groups[key] = [_read_run(r) for r in runs]
    if not groups:
        raise PresetCodeError(BAD_CODE)
    return {"name": clean_name(name) or "Shared preset", "groups": groups}


# ---- putting it on this PC's lights ----------------------------------------------------------------

def state_of(run: dict) -> dict:
    """A full light state (what a saved preset holds per light) for a run."""
    patch = {"on": not run["off"], "mode": run["mode"], "color": run["color"],
             "brightness": run["brightness"]}
    if run["mode"] == "effect":
        patch.update(effect=run["effect"], color2=run["color2"], speed=run["speed"], my_colors=run.get("my_colors", []))
    return LightState().patched(patch).to_dict()


def place(groups: dict[str, list[dict]], lights: dict[str, list[str]]) -> dict[str, dict]:
    """{light id: state}. lights: {"pc": [ids, left to right], "room": [...]}. Each light takes the run
    its middle falls in when the runs share the width in proportion to their weights, so three
    lights get red, red, blue from two runs of weights 2 and 1, and six get red x4, blue x2.
    A group the code doesn't have leaves its lights out."""
    out: dict[str, dict] = {}
    for key, runs in groups.items():
        ids = lights.get(key) or []
        total = sum(r["w"] for r in runs)
        edges, at = [], 0
        for r in runs:
            at += r["w"]
            edges.append(at)
        for i, dev_id in enumerate(ids):
            x = (i + 0.5) / len(ids) * total
            k = next((j for j, edge in enumerate(edges) if x < edge), len(runs) - 1)
            out[dev_id] = state_of(runs[k])
    return out
