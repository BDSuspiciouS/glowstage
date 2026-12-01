"""The lights plan: what the app tells Glowstage Service about the PC's lights, so the service can act when the app can't.

Two things need the service. At shutdown the app has a few seconds and is sometimes killed first, so the
service switches the PC's lights off too (it gets Windows' "pre-shutdown" before it). And before anybody
has signed in no app runs at all, so the service puts the lights back the way they were when the PC went
down. The plan is the whole of what it needs to know, and it comes over the pipe from any signed-in user,
so it is small and every part of it is checked (validate) before anything is kept:

    {"shutdown_off": ["<controller key>", ...],
     "boot": [{"key": "<controller key>", "colors": [[r, g, b], ...]}, ...]}

  shutdown_off  the OpenRGB controllers to switch off when Windows shuts down: empty when that setting is off,
                and without the lights you leave alone.
  boot          each controller's last colors, one per LED in the controller's own order, or a single color for
                "every LED" (most lights show one color). Empty when "lights on at startup" is off or the lights were off.
  A part left out means "as it was": the service keeps what it has. (The app doesn't know the colors before its
  lights are there, and must not wipe the last ones the service has.)

A controller key names an OpenRGB controller the same way after every restart: its name and where it sits
(plan_key). This module is used on both sides (the app builds, the service checks and keeps), so it
imports nothing of either.
"""

from __future__ import annotations

import hashlib
import json
import re

MAX_CONTROLLERS = 64        # in either list
MAX_COLORS = 2048           # per controller (one per LED)
MAX_KEY = 512               # characters in a controller key
MAX_BYTES = 48 * 1024       # the app keeps a plan under this: the pipe takes 64 KiB a request
PARTS = ("shutdown_off", "boot")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class PlanError(ValueError):
    """A plan that isn't one (the text is for the log and for whoever sent it)."""


def plan_key(name: str, location: str = "") -> str:
    """The key of an OpenRGB controller: its name and its location ("HID: ...", "I2C: ..."), which stay the same
    when OpenRGB restarts and don't depend on which other controllers are there. Never longer than MAX_KEY."""
    key = _CONTROL.sub("?", f"{name or ''}@{location or ''}")
    if len(key) > MAX_KEY:
        key = key[:MAX_KEY - 41] + "#" + hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()
    return key


def _key(value, what: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_KEY or _CONTROL.search(value):
        raise PlanError(f"{what} isn't a controller key")
    return value


def _channel(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
        raise PlanError("a color channel is a whole number from 0 to 255")
    return value


def _colors(value) -> list[list[int]]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_COLORS:
        raise PlanError(f"a controller has 1 to {MAX_COLORS} colors")
    out = []
    for c in value:
        if not isinstance(c, list) or len(c) != 3:
            raise PlanError("a color is [red, green, blue]")
        out.append([_channel(c[0]), _channel(c[1]), _channel(c[2])])
    return out


def validate(plan) -> dict:
    """The plan in its plain form: only the parts that are there, every value checked. PlanError for anything else
    (a wrong type, a part too long, a color out of range, a part that isn't one, a key twice)."""
    if not isinstance(plan, dict):
        raise PlanError("a plan is one JSON object")
    unknown = sorted(str(k) for k in plan if k not in PARTS)
    if unknown:
        raise PlanError(f"a plan has no part called {unknown[0][:40]!r}")
    out: dict = {}
    if "shutdown_off" in plan:
        keys = plan["shutdown_off"]
        if not isinstance(keys, list) or len(keys) > MAX_CONTROLLERS:
            raise PlanError(f"shutdown_off is a list of at most {MAX_CONTROLLERS} controller keys")
        out["shutdown_off"] = [_key(k, "an entry of shutdown_off") for k in keys]
        if len(set(out["shutdown_off"])) != len(out["shutdown_off"]):
            raise PlanError("shutdown_off names a controller twice")
    if "boot" in plan:
        entries = plan["boot"]
        if not isinstance(entries, list) or len(entries) > MAX_CONTROLLERS:
            raise PlanError(f"boot is a list of at most {MAX_CONTROLLERS} controllers")
        boot = []
        for e in entries:
            if not isinstance(e, dict) or set(e) != {"key", "colors"}:
                raise PlanError('an entry of boot is {"key", "colors"}')
            boot.append({"key": _key(e["key"], "the key of a boot entry"), "colors": _colors(e["colors"])})
        if len({e["key"] for e in boot}) != len(boot):
            raise PlanError("boot names a controller twice")
        out["boot"] = boot
    return out


def merged(old: dict, new: dict) -> dict:
    """What the service keeps after `new`: its parts replace the old ones, the parts it leaves out stay."""
    return {"shutdown_off": list(new.get("shutdown_off", old.get("shutdown_off", []))),
            "boot": list(new.get("boot", old.get("boot", [])))}


def uniform(colors: list) -> list:
    """[c] when every LED has the same color (the usual case), else the list as it is."""
    first = tuple(colors[0])
    return [list(first)] if all(tuple(c) == first for c in colors) else [list(c) for c in colors]


def fit(plan: dict, limit: int = MAX_BYTES) -> dict:
    """The plan with its longest color lists cut down to one color each (the first lit one) until it is under `limit` bytes."""
    def size() -> int:
        return len(json.dumps(plan, separators=(",", ":")))
    while size() > limit:
        longest = max((e for e in plan.get("boot", ()) if len(e["colors"]) > 1), key=lambda e: len(e["colors"]), default=None)
        if longest is None:
            break
        lit = next((c for c in longest["colors"] if any(c)), longest["colors"][0])
        longest["colors"] = [list(lit)]
    return plan


def build(manager, final: bool = False) -> dict:
    """The plan for the lights the manager has now (see the top of this file). `final` is the app quitting or
    Windows shutting down: only then are the colors in it (while the app runs they change all the time, and
    the service only needs the ones the lights ended on). Lights that are left alone stay out of both lists,
    and so does a controller one of whose lights is left alone (it can only be switched off as a whole)."""
    settings = manager.config["settings"]
    left = manager.left_alone_ids()
    groups: dict[str, list] = {}
    for dev in list(manager.devices.values()):
        key = dev.plan_key() if hasattr(dev, "plan_key") else ""
        if key:
            groups.setdefault(key, []).append(dev)
    plan: dict = {}
    mine = {k: g for k, g in groups.items() if any(d.online for d in g) and not any(d.id in left for d in g)}
    if not settings.get("pc_lights_off_at_shutdown", True):
        plan["shutdown_off"] = []
    elif groups:
        plan["shutdown_off"] = sorted(mine)[:MAX_CONTROLLERS]
    if not settings.get("lights_on_at_startup", True):
        plan["boot"] = []
    elif final and groups:
        boot = []
        known = any(any(d.online for d in g) for k, g in groups.items() if k not in mine)     # (a light you now leave alone: its old colors go)
        for key in sorted(mine):
            colors = mine[key][0].controller_colors(mine[key])
            if not colors or len(colors) > MAX_COLORS:
                continue
            known = True
            if any(any(c) for c in colors):         # (lights that were off stay off: nothing to put back)
                boot.append({"key": key, "colors": uniform([[min(255, max(0, int(v))) for v in c] for c in colors])})
        if known:
            plan["boot"] = boot[:MAX_CONTROLLERS]
    return fit(plan)


def signature(manager) -> str:
    """What the plan holds apart from colors, as text: the app sends a plan again when this changes."""
    settings = manager.config["settings"]
    plan = build(manager)
    return json.dumps([plan, bool(settings.get("pc_lights_off_at_shutdown", True)),
                       bool(settings.get("lights_on_at_startup", True)),
                       bool(settings.get("room_lights_off_at_shutdown", True)),
                       sorted(manager.left_alone_ids())], sort_keys=True)
