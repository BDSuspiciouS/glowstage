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
BOOT_WAIT = 20.0            # seconds OpenRGB gets to start and show its lights
BOOT_EVERY = 1.0            # seconds between two looks at OpenRGB while it starts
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


def switch_off(keys: list[str], port: int, *, budget: float = SHUTDOWN_BUDGET, connect=connect, color=make_color) -> bool:
    """The controllers in `keys` (plan keys) to black, in `budget` seconds at most. False when it didn't all work out."""
    if not keys:
        return True

    def work(box: dict) -> None:
        client = box["client"] = connect(port)
        try:
            found = controllers(client)
            black = color(0, 0, 0)
            for key in keys:
                dev = found.get(key)
                if dev is None:
                    log.info("Shutdown: no controller %s any more", key[:60])
                    continue
                try:
                    dev.set_custom_mode()
                    dev.set_colors([black] * len(dev.leds), fast=True)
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
               nobody_signed_in: Callable[[], bool] = lambda: True, clock=time.monotonic) -> int:
    """Put the planned colors on the controllers as OpenRGB shows them (it opens its server before it has found
    every light, so this looks again until the list of controllers stops growing), for `wait` seconds at most.
    Stops at once when `stop` is set or somebody signs in (the app takes over then). Returns how many controllers got colors."""
    stop = stop or threading.Event()
    todo = {e["key"]: e["colors"] for e in entries}
    done: set[str] = set()
    end = clock() + wait
    seen = -1
    stable = 0
    while todo.keys() - done and not stop.is_set() and clock() < end:
        if not nobody_signed_in():
            log.info("Boot lights: somebody signed in, so the app takes over")
            break
        left = max(0.5, min(5.0, end - clock()))

        def work(box: dict) -> None:
            nonlocal seen, stable
            client = box["client"] = connect(port)
            try:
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
                    log.info("Boot lights: %s set", getattr(dev, "name", key[:60]))
                stable = stable + 1 if len(found) == seen else 0
                seen = len(found)
            finally:
                close(client)

        if not bounded(work, left, "lights-boot", logging.DEBUG):      # (a refused connection is what OpenRGB sounds like while it starts)
            stable = 0
        elif stable >= 2 and seen > 0:
            break               # (the same controllers twice: OpenRGB is done looking; the rest aren't here)
        if not todo.keys() - done:
            break
        stop.wait(every)
    missing = todo.keys() - done
    if missing:
        log.info("Boot lights: %d of %d controllers weren't there", len(missing), len(todo))
    return len(done)
