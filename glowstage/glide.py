"""Change slowly into a preset: a schedule entry "Late night over 30 minutes" at 21:30 doesn't switch
the lights at once, it lets them glide from what they show to the preset's colors and brightness over
that time, like a sunset. A wake-up can end the same way: after it reaches its bright warm white, the
lights glide for about a minute into the preset you chose ("then Focus").

It steps the lights the way the sleep timer and the wake-up do (a step every few seconds, the lights
changed through the manager with cause(ramp=True): the whole glide is one line in "Why did my lights
change?"). Only plain colors and brightness glide:
  - a light that shows a plain color goes there step by step (color and brightness together);
  - a light that is off and comes on, or whose preset look is an effect (a moving look), gets the
    preset's look at the start but dim, and its brightness then glides up to the preset's: an effect
    can't be mixed with another look, and a look that waits for the last minute would jump on you
    just when you are falling asleep. Dim at the start is calm: a light that was off wakes at 1 %;
  - a light the preset switches off dims and goes off at the end;
  - nothing else about a light changes until the end, when every light gets the preset's exact look.

Nothing is saved on the way: if Glowstage or Windows stops halfway, the lights come back as they were
saved. At the end the preset is saved. A light you (or anything else, a preset, a timer) change
meanwhile is yours again: the glide leaves it alone, and it ends when no light is left. One Undo step
puts all of them back as they were before it began. Lights that are slow to answer (Wi-Fi lights like
Hue, Govee, Elgato, Shelly: show.SLOW_FPS) get a step only every SLOW_STEP seconds, so a long glide
doesn't flood them with commands.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from .colors import hex_to_rgb, lerp, rgb_to_hex
from .show import SLOW_FPS

log = logging.getLogger(__name__)

CHOICES = (5, 15, 30, 60)     # minutes, as offered ("Over 5 minutes", ...); 0 is "Now": no glide
STEP = 5.0                    # seconds between two steps (5 minutes is 60 steps: about 1.7 % of brightness each)
SLOW_STEP = 10.0              # ... for lights that are slow to answer
THEN_SECONDS = 60.0           # a wake-up's glide into its "then" preset
LOWEST = 1                    # % a light that goes off dims to before it switches off at the end


@dataclass
class Light:
    kind: str                       # "fade" (color and brightness), "rise" (brightness, look shown at once), "dim" (brightness down) or "jump" (the end only)
    final: dict                     # what the preset sets on this light: all of it, at the end
    n: int = 0                      # change count after our last step
    start: dict | None = None       # "rise": the look at the start
    rgb: tuple = ((0, 0, 0), (0, 0, 0))
    bright: tuple = (0, 0)
    slow: bool = False
    sent: float = 0.0               # the clock at the last step sent to this light


class PresetGlide:
    def __init__(self, manager):
        self.manager = manager
        self.started = 0.0          # time.time() when it started, 0 when no glide runs
        self.until = 0.0            # ... when the lights show the preset
        self.preset = ""
        self.by = ""                # the cause the log gives its steps
        self._last = 0.0            # the clock at the last step: to see that it was set back
        self._lights: dict[str, Light] = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self.until > 0

    def describe(self) -> dict | None:
        if not self.active:
            return None
        return {"preset": self.preset, "until": self.until, "lights": len(self._lights)}

    def start(self, name: str, seconds: float, by: str = "", now: float | None = None,
              ids=None, undo: bool = True) -> bool:
        """Begin gliding into the preset `name` over `seconds`, from `now`. ids: only these lights (a
        wake-up's own). undo: one Undo step before it (a schedule's own glide; the end of a wake-up has
        none, like the wake-up itself). False when there is nothing to do (no such preset, or no light
        that it sets and isn't left alone): the lights are not touched."""
        m = self.manager
        preset = next((p for p in m.config["presets"] if p["name"] == name), None)
        if preset is None:
            log.info("Slow change: the preset %s is gone, nothing started", name)
            return False
        self.cancel()                   # a second glide replaces the first (the lights stay where they are now)
        with self._lock:
            now = time.time() if now is None else now
            with m.lock:
                patches = m.preset_patches(preset, m.targets() if ids is None else [i for i in m.targets() if i in set(ids)])
                lights = {i: self._plan(m.states[i], patch, m.devices[i]) for i, patch in patches.items() if i in m.states}
            if not lights:
                log.info("Slow change: no light for %s", name)
                return False
            if undo:
                m.remember(f"Preset {name} slowly")
            self.preset, self.by = name, by or getattr(m._cause, "text", "") or "Schedule"
            self.started = self._last = now
            self.until = now + max(1.0, float(seconds))
            self._lights = lights
            for light in lights.values():
                light.sent = now
            log.info("Slow change: %d lights glide into %s in %d s", len(lights), name, seconds)
            starts = {i: light.start for i, light in lights.items() if light.start}
            with m.cause(self.by, ramp=True), m.saying(f"Preset {name}"):
                m._apply(starts, preset=name, save=False)       # (the preset is the one that shows from now: that is where they go)
            for i in lights:
                lights[i].n = m.touches(i)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="preset-glide", daemon=True)
            self._thread.start()
        self._wake.set()
        m._changed()
        return True

    @staticmethod
    def _plan(now, patch: dict, dev) -> Light:
        """How one light gets from its look now to the preset's patch."""
        goal = now.patched(patch)
        slow = getattr(dev, "max_fps", 30) <= SLOW_FPS
        final = patch
        if not goal.on:
            if now.on:
                if "brightness" not in final:       # (a preset that only says "off": the light keeps the brightness it had, not the dim it went off at)
                    final = {**final, "brightness": now.brightness}
                return Light("dim", final, bright=(now.brightness, LOWEST), slow=slow)
            return Light("jump", final, slow=slow)
        plain = goal.mode == "color" and goal.pulse == 0
        if plain and now.on and now.mode == "color" and now.pulse == 0:
            return Light("fade", final, rgb=(hex_to_rgb(now.color), hex_to_rgb(goal.color)),
                         bright=(now.brightness, goal.brightness), slow=slow)
        low = LOWEST if not now.on else min(now.brightness, goal.brightness)
        return Light("rise", final, start={**patch, "on": True, "brightness": min(low, goal.brightness)},
                     bright=(min(low, goal.brightness), goal.brightness), slow=slow)

    def cancel(self) -> None:
        """Stop: the lights stay as they are now (Undo puts them back as they were before)."""
        with self._lock:
            if self.active:
                self._end("replaced or stopped")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(STEP)
            self._wake.clear()
            try:
                if not self.tick(time.time()):
                    return
            except Exception:
                log.exception("Slow change step failed")

    def tick(self, now: float) -> bool:
        """One step (or the end). False once no glide runs."""
        m = self.manager
        with self._lock:
            if not self.active:
                return False
            # A light changed by anything else since our last step is yours again.
            self._lights = {i: light for i, light in self._lights.items() if i in m.states and m.touches(i) == light.n}
            if not self._lights:
                self._end("every light was changed by hand")
                return False
            if now < self._last:                # the clock was set back: the time that was left stays what it was
                self.started -= self._last - now
                self.until -= self._last - now
            self._last = now
            active = m.config["settings"].get("active_preset", "")      # ("" once a light was changed by hand: it stays that)
            if now >= self.until:
                with m.cause(self.by, ramp=True), m.saying(f"Preset {self.preset}"):
                    m._apply({i: light.final for i, light in self._lights.items()}, preset=active)    # saved: the preset is what stays
                self._end("done")
                return False
            k = (now - self.started) / (self.until - self.started)
            patches = {}
            for i, light in self._lights.items():
                if light.kind == "jump" or (light.slow and now - light.sent < SLOW_STEP):
                    continue
                patch = {"brightness": round(light.bright[0] + (light.bright[1] - light.bright[0]) * k)}
                if light.kind == "fade":
                    patch["color"] = rgb_to_hex(lerp(light.rgb[0], light.rgb[1], k))
                st = m.states[i]
                if any(getattr(st, key) != value for key, value in patch.items()):
                    patches[i] = patch
                    light.sent = now
            if patches:
                with m.cause(self.by, ramp=True), m.saying(f"Preset {self.preset}"):
                    m._apply(patches, preset=active, save=False)
                for i in patches:
                    self._lights[i].n = m.touches(i)
            return True

    def _end(self, why: str) -> None:
        log.info("Slow change over: %s", why)
        self.started = self.until = 0.0
        self.preset = self.by = ""
        self._lights = {}
        self.manager._changed()
