"""What Glowstage Service does with the PC's lights (the plan the app hands it: lightsplan.py).

  at shutdown          switch the planned controllers off, in about three seconds and never longer;
  at boot, before      start the service's own OpenRGB (only a copy that is installed already) and put each
  anybody signs in     controller's last colors back.

It speaks to OpenRGB through its SDK on 127.0.0.1, in the port the service's OpenRGB runs on, with the same
OpenRGB library the app uses. Nothing in here may hang the shutdown or the start: every connection is
made and used on a thread of its own that is waited for with a hard limit (a library call can wait for a
socket longer than any timeout set on it), and what goes wrong is logged and then ignored.

What can only be tried on a real PC (an OpenRGB with lights on it, Windows' own shutdown) is left to
`connect` and the callers in service.py; everything here takes those as parameters.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

from . import lightsplan

log = logging.getLogger(__name__)

PLAN_FILE = "lights-plan.json"
MAX_PLAN_FILE = 256 * 1024
HOST = "127.0.0.1"
CLIENT_NAME = "Glowstage Service"
PROTOCOL_VERSION = 3        # (as devices/openrgb_dev.py: version 3 skips the plugin list OpenRGB 1.x never answers)
SHUTDOWN_BUDGET = 3.0       # seconds in all for switching lights off when Windows shuts down
BOOT_WAIT = 60.0            # seconds OpenRGB gets to show its lights, from when it first answers (it finds the RAM first, the
                            # USB devices and the motherboard seconds later); it gets as long again to start answering
BOOT_EVERY = 1.0            # seconds between two looks at OpenRGB while it starts
BOOT_EVERY_LATE = 2.0       # ... and after the first 15 seconds
LAST_FILE = "lights-last.json"
MAX_LAST_FILE = 16 * 1024
MAX_NAMES = 8               # (controllers named in the result of one boot or shutdown)
SOCKET_TIMEOUT = 1.0


class PlanStore:
    """The plan in the service's folder, written whole and renamed into place (a power cut leaves the old one)."""

    def __init__(self, directory: Path):
        self.path = Path(directory) / PLAN_FILE
        self._lock = threading.Lock()

    def load(self) -> dict:
        """The plan kept, or an empty one when there is none or it isn't a plan any more."""
        empty = {"shutdown_off": [], "boot": []}
        try:
            with open(self.path, "rb") as f:
                data = f.read(MAX_PLAN_FILE + 1)
            if len(data) > MAX_PLAN_FILE:
                raise lightsplan.PlanError("the file is far bigger than a plan")
            return lightsplan.merged(empty, lightsplan.validate(json.loads(data.decode("utf-8"))))
        except FileNotFoundError:
            return empty
        except (OSError, ValueError) as e:        # (PlanError is a ValueError, and so are bad JSON and bad UTF-8)
            log.warning("%s can't be used (%s); starting without a plan", PLAN_FILE, e)
            return empty

    def update(self, new: dict) -> dict:
        """Keep the checked parts of `new` (the others stay as they were). Returns what is kept now."""
        with self._lock:
            old = self.load()
            plan = lightsplan.merged(old, lightsplan.validate(new))
            if plan != old or not self.path.exists():
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps(plan, separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, self.path)
            return plan


def clean_result(value) -> dict | None:
    """The result of one boot or shutdown as plain numbers and short strings, or None when it isn't one."""
    if not isinstance(value, dict):
        return None

    def count(name):
        n = value.get(name)
        return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 100000 else None
    at, planned, done = value.get("at"), count("planned"), count("done")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or planned is None or done is None:
        return None
    names = value.get("missing")
    names = [str(n)[:80] for n in names[:MAX_NAMES] if isinstance(n, str)] if isinstance(names, list) else []
    out = {"at": int(at), "planned": planned, "done": done, "missing": names}
    if isinstance(value.get("ended"), str):
        out["ended"] = value["ended"][:20]
    return out


def names_of(keys) -> list[str]:
    """What the user knows a controller by: the name part of its plan key (before the "@" of its location)."""
    return [k.split("@", 1)[0][:80] for k in sorted(keys)][:MAX_NAMES]


class LastStore:
    """What the last boot and the last shutdown did with the lights, kept in memory and in the service's folder
    (written whole and renamed into place), for Setup → App. {"boot": {...}, "shutdown": {...}}, each:
    {"at": seconds since 1970, "planned": n, "done": n (set or switched off), "missing": [names of controllers that
    weren't found], "ended": why a boot stopped}. Nothing here may fail the service: a file that can't be written is logged."""

    def __init__(self, directory: Path):
        self.path = Path(directory) / LAST_FILE
        self._lock = threading.Lock()
        self._data: dict | None = None

    def _read(self) -> dict:
        try:
            with open(self.path, "rb") as f:
                raw = f.read(MAX_LAST_FILE + 1)
            if len(raw) > MAX_LAST_FILE:
                return {}
            data = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError):
            return {}
        out = {}
        for kind in ("boot", "shutdown"):
            one = clean_result(data.get(kind)) if isinstance(data, dict) else None
            if one:
                out[kind] = one
        return out

    def load(self) -> dict:
        with self._lock:
            if self._data is None:
                self._data = self._read()
            return json.loads(json.dumps(self._data))

    def save(self, kind: str, result: dict) -> None:
        one = clean_result(result)
        if kind not in ("boot", "shutdown") or not one:
            return
        with self._lock:
            if self._data is None:
                self._data = self._read()
            self._data[kind] = one
            try:
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps(self._data, separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError as e:
                log.warning("%s can't be written (%s); the result stays in memory", LAST_FILE, e)


# ---- OpenRGB ------------------------------------------------------------------------------------------

def connect(port: int, timeout: float = SOCKET_TIMEOUT):
    """A client of the OpenRGB SDK on this PC, with a short wait on every read (the library's own is ten seconds)."""
    from openrgb import OpenRGBClient
    client = OpenRGBClient(HOST, int(port), CLIENT_NAME, protocol_version=PROTOCOL_VERSION)
    try:
        client.comms.sock.settimeout(timeout)
    except Exception:
        pass
    return client


def pick_port(home: int = 6742) -> int:
    """The port for the OpenRGB the service starts at boot: OpenRGB's own when it can be opened, else the first spare
    one next to it (Windows keeps blocks of ports for itself; the same order as devices/openrgb_dev.pick_port)."""
    import socket

    def free(port: int) -> bool:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
            s.bind((HOST, port))
            return True
        except OSError:
            return False
        finally:
            s.close()
    for step in (0, *range(1, 31), *range(1000, 30001, 1000)):
        if home + step < 65536 and free(home + step):
            return home + step
    return home


def make_color(r: int, g: int, b: int):
    from openrgb.utils import RGBColor
    return RGBColor(r, g, b)


def close(client) -> None:
    try:
        client.disconnect()
    except Exception:
        pass


def controllers(client) -> dict:
    """plan key -> OpenRGB controller, for what the client sees."""
    found = {}
    for dev in getattr(client, "devices", None) or []:
        if dev is not None:
            found[lightsplan.plan_key(getattr(dev, "name", ""), getattr(getattr(dev, "metadata", None), "location", ""))] = dev
    return found


def bounded(work: Callable[[dict], None], seconds: float, name: str, level: int = logging.WARNING) -> bool:
    """Run work(box) on a thread of its own and wait for it at most `seconds`. False when it didn't finish (the
    thread is left behind, a daemon: it ends with the process or when its socket gives up). box["client"] is what
    the work connected, so a late one can be closed from here."""
    box: dict = {}

    def run() -> None:
        try:
            work(box)
            box["done"] = True
        except Exception as e:
            box["error"] = e

    t = threading.Thread(target=run, name=name, daemon=True)
    t.start()
    t.join(max(0.0, seconds))
    if t.is_alive():
        if box.get("client") is not None:
            close(box["client"])        # (that ends a read the thread waits in)
        return False
    if "error" in box:
        log.log(level, "%s: %s", name, box["error"])
        return False
    return True


def switch_off(keys: list[str], port: int, *, budget: float = SHUTDOWN_BUDGET, connect=connect, color=make_color,
               result: dict | None = None) -> bool:
    """The controllers in `keys` (plan keys) to black, in `budget` seconds at most. False when it didn't all work out.
    `result` (when given) gets "planned", "done" and "missing" (names of the controllers that weren't there)."""
    result = result if result is not None else {}
    result.update(planned=len(keys), done=0, missing=[])
    if not keys:
        return True
    gone: list[str] = []

    def work(box: dict) -> None:
        client = box["client"] = connect(port)
        try:
            found = controllers(client)
            black = color(0, 0, 0)
            for key in keys:
                dev = found.get(key)
                if dev is None:
                    log.info("Shutdown: no controller %s any more", key[:60])
                    gone.append(key)
                    result["missing"] = names_of(gone)
                    continue
                try:
                    dev.set_custom_mode()
                    dev.set_colors([black] * len(dev.leds), fast=True)
                    result["done"] += 1
                    log.info("Shutdown: switched off %s", getattr(dev, "name", key[:60]))
                except Exception as e:
                    log.warning("Shutdown: switching %s off failed: %s", key[:60], e)
        finally:
            close(client)

    ok = bounded(work, budget, "lights-off")
    if not ok:
        log.warning("Shutdown: the lights weren't switched off within %.1f seconds", budget)
    return ok


def boot_colors(dev, colors: list) -> list | None:
    """The colors to send one controller: one per LED, or the single one for all of them. None when the number
    isn't the controller's (its lights changed since the plan was made)."""
    n = len(dev.leds)
    if len(colors) == 1:
        return [tuple(colors[0])] * n
    return [tuple(c) for c in colors] if len(colors) == n else None


def apply_boot(entries: list[dict], port: int, *, wait: float = BOOT_WAIT, every: float = BOOT_EVERY,
               connect=connect, color=make_color, stop: threading.Event | None = None,
               nobody_signed_in: Callable[[], bool] = lambda: True, clock=time.monotonic,
               result: dict | None = None) -> int:
    """Put the planned colors on the controllers as OpenRGB shows them. OpenRGB opens its server before it has found
    every light (the RAM comes first, the USB devices and the motherboard seconds later, with pauses in between), so
    this keeps looking, and gives each controller its colors as soon as it shows up, until every planned controller is
    set or `wait` seconds have passed since OpenRGB first answered (a count of controllers that stays the same
    means nothing while a planned one is missing). Stops at once when `stop` is set or somebody signs in (the app takes
    over then). Returns how many controllers were dealt with. `result` (when given) gets "planned", "done" (how many
    got colors), "missing" (names of the planned controllers never found, when the time ran out) and "ended" ("done",
    "deadline", "signed_in" or "stopped")."""
    stop = stop or threading.Event()
    result = result if result is not None else {}
    todo = {e["key"]: e["colors"] for e in entries}
    done: set[str] = set()          # (dealt with: set, or left alone because its LEDs changed)
    applied: set[str] = set()
    start = clock()
    end = start + wait              # (until OpenRGB answers: as long again as it gets to show its lights)
    answered = False
    ended = "deadline"
    while True:
        if not todo.keys() - done:
            ended = "done"
            break
        if stop.is_set():
            ended = "stopped"
            break
        if clock() >= end:
            break
        if not nobody_signed_in():
            log.info("Boot lights: somebody signed in, so the app takes over")
            ended = "signed_in"
            break
        left = max(0.5, min(5.0, end - clock()))

        def work(box: dict) -> None:
            nonlocal answered, end
            client = box["client"] = connect(port)
            try:
                if not answered:
                    answered = True
                    end = clock() + wait        # (the time to show its lights counts from the first answer)
                found = controllers(client)
                for key in sorted(todo.keys() - done):
                    dev = found.get(key)
                    if dev is None:
                        continue
                    colors = boot_colors(dev, todo[key])
                    if colors is None:
                        log.info("Boot lights: %s has a different number of LEDs now; left as it is", key[:60])
                        done.add(key)
                        continue
                    dev.set_custom_mode()
                    dev.set_colors([color(*c) for c in colors], fast=True)
                    done.add(key)
                    applied.add(key)
                    log.info("Boot lights: %s set", getattr(dev, "name", key[:60]))
            finally:
                close(client)

        bounded(work, left, "lights-boot", logging.DEBUG)       # (a refused connection is what OpenRGB sounds like while it starts)
        if not todo.keys() - done:
            continue
        stop.wait(every if clock() - start < 15.0 else max(every, BOOT_EVERY_LATE))
    missing = todo.keys() - done
    if missing:
        log.info("Boot lights: %d of %d controllers weren't there", len(missing), len(todo))
    result.update(planned=len(todo), done=len(applied), missing=names_of(missing) if ended == "deadline" else [], ended=ended)
    return len(done)
