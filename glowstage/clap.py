"""Clap twice to switch the lights (Setup → Automatic → Signals), like the old clap-on, clap-off lamps.

Two quick claps switch the lights you pick off when any of them is on, and on when all of them are off:
the room's lights, all lights or one of your groups. Off until you switch it on. It is one change like a
click in the tray: one step for Undo, it shows in "Why did my lights change?" as done by "Clap", lights
you leave alone stay as they are and the night limit still applies. The colors that tell you something
(the muted microphone, no internet, rain on the way) stay on their lights, as they do for the tray.
Quiet hours don't hold it back: a clap is your own gesture, not something that happens by itself.

Privacy, the same as sound alerts (sound_alerts.py): the sound is analyzed on this PC as it comes in and
thrown away; nothing is recorded, saved or sent. It reads the same microphone you chose for sound alerts,
on the same thread, so the microphone is opened once however many of the two are on, and let go when both
are off. With sound alerts off, the microphone is read for claps only: no model is loaded for that.

How it hears two claps (plain signal processing, no model and no Windows; a clap is a sharp burst, and
the model's half-second steps are too coarse to see two of them):
  - the sound is cut into 5 ms frames and each frame's loudness is measured on the sound with its low
    tones taken away (a slam, a bass drum and a voice are low; a clap is broadband);
  - a clap is a frame that is loud for this room (10 times the room's background level, which the
    detector follows by itself, and never below a fixed level), at least 4 times louder than the 15 ms
    before it (a sharp start), with much of its sound in the high tones, that is over within 80 ms;
  - two claps are 0.2 to 0.9 seconds apart (start to start), with quiet before the first one (nothing
    loud for 1 s) and quiet after the second one (for twice the gap, between 0.6 and 0.9 s, so it
    switches about a second after you start clapping), so a third clap, a voice, a slam, music or noise
    that goes on cancels it: three claps in a row are not two claps;
  - after it acts it waits 4 seconds, and the first second of listening only learns the room's level.
It does nothing while the PC plays music (drums are claps too): the light show's listener knows when the
PC plays sound, and the same microphone that sound alerts listens with knows when it hears music.
"""

from __future__ import annotations

import collections
import logging
import threading
import time

import numpy as np

from .audio import RATE

log = logging.getLogger(__name__)

# ---- the numbers ------------------------------------------------------------------------------

FRAME = 0.005             # seconds in one frame
WARMUP = 1.0              # seconds at the start that only learn the room's level
HIGH_PASS = 0.95          # the sound is taken as x[n] - 0.95 x[n-1]: low tones fall away, a clap's hiss stays
ABS_MIN = 0.02            # a clap's loudest frame is at least this (RMS of the high tones, full scale = 1): about -34 dB
RATIO = 10.0              # ... and this many times the room's background level (20 dB)
RISE = 4.0                # a sharp start: this many times louder than the 15 ms before it (12 dB)
HF_SHARE = 0.45           # broadband: the high tones are this much of the burst's loudness (white noise: 1.4, a voice: 0.3)
MAX_FRAMES = 16           # a clap is over within 80 ms of loud frames; longer is a slam, a voice or noise
TAIL = 0.15               # a burst is over once it stays under this share of its peak ...
END_FRAMES = 3            # ... for 15 ms
SHADOW = 0.15             # right after a burst, the room's echo under a quarter of its peak isn't a new sound
MIN_FLOOR = 1e-4
QUIET_BEFORE = 1.0        # seconds without anything loud before the first clap (more than MAX_GAP: a beat that comes every second or faster is never a first clap)
MIN_GAP, MAX_GAP = 0.2, 0.9      # seconds from the start of one clap to the start of the other
AFTER_LEAST, AFTER_MOST = 0.6, 0.9     # quiet after the second clap: twice the gap, between these
COOLDOWN = 4.0            # seconds after it acts in which it hears nothing
TEST_SECONDS = 120.0      # "Test" in Setup listens this long without switching anything
MUSIC_WAIT = 2.0          # seconds a heard "music" keeps it from acting
RECENT = 6.0              # seconds "Heard: two claps" stays on the screen

DEFAULTS = {"on": False, "lights": "room"}
CHOICES = ("room", "all")
BAD_LIGHTS = "Choose which lights from the list"


# ---- the settings -----------------------------------------------------------------------------

def clean_lights(value, groups: list[str]) -> str:
    """"room" (the room's lights), "all" or "group:<name>" (one of your groups, in the name it has). ValueError otherwise."""
    value = str(value or "").strip()
    if value in CHOICES:
        return value
    if value.startswith("group:"):
        name = next((g for g in groups if g.casefold() == value[6:].strip().casefold()), None)
        if name is not None:
            return "group:" + name
    raise ValueError(BAD_LIGHTS)


def clean_settings(raw, current, groups: list[str]) -> dict:
    """The saved setting with `raw` (any of "on", "lights") put over `current`, checked. ValueError for what can't be."""
    if not isinstance(raw, dict):
        raise ValueError("Nothing to change")
    cur = stored(current)
    if "on" in raw:
        cur["on"] = bool(raw["on"])
    if "lights" in raw:
        cur["lights"] = clean_lights(raw["lights"], groups)
    return cur


def stored(raw) -> dict:
    """What is saved, read leniently (a damaged value is the default): never raises."""
    raw = raw if isinstance(raw, dict) else {}
    lights = raw.get("lights")
    return {"on": bool(raw.get("on")), "lights": lights.strip()[:80] if isinstance(lights, str) and lights.strip() else DEFAULTS["lights"]}


# ---- the pure part: two claps in the sound ----------------------------------------------------

class ClapDetector:
    """Hears two claps in mono sound handed over block after block (any size). Everything is timed on the
    sound itself, so it doesn't depend on the clock. `feed` returns how many times two claps were heard."""

    def __init__(self, rate: int = RATE):
        self.rate = rate
        self.size = max(8, int(rate * FRAME))
        self.reset()

    def reset(self) -> None:
        """Forget everything (a microphone that starts again)."""
        self._rest = np.zeros(0, dtype=np.float32)       # (less than one frame, waiting for the rest of it)
        self._prev = 0.0                                  # the sample before the next one, for the high-pass
        self.t = 0.0                                      # seconds of sound seen
        self.floor: float | None = None                   # the room's background level
        self._recent: collections.deque[float] = collections.deque(maxlen=4)
        self._last_loud = -1e9                            # when something loud last ended
        self._ev: dict | None = None                      # the burst going on
        self._claps: list[float] = []                     # starts of the claps waiting for a second one or for quiet
        self._decide = 0.0                                # ... the time the pair is allowed to count
        self._shadow = (0.0, 0.0)
        self._cool = -1e9
        self.gap = 0.0                                    # the gap of the last pair heard

    def threshold(self) -> float:
        """How loud a frame must be now to count as a sound."""
        return max(ABS_MIN, (self.floor or 0.0) * RATIO)

    def feed(self, block, hold: bool = False) -> int:
        """`block`: mono samples (float, -1 to 1). `hold`: something that must not be a clap is going on (music):
        nothing is heard, and what was heard so far is dropped."""
        x = np.nan_to_num(np.asarray(block, dtype=np.float32).reshape(-1), nan=0.0, posinf=0.0, neginf=0.0)
        if x.size == 0:
            return 0
        data = np.concatenate([self._rest, x])
        whole = (len(data) // self.size) * self.size
        self._rest = data[whole:]
        if whole == 0:
            return 0
        seg = data[:whole]
        before = np.concatenate([[self._prev], seg[:-1]]).astype(np.float32)
        self._prev = float(seg[-1])
        high = (seg - HIGH_PASS * before).reshape(-1, self.size)
        loudness = np.sqrt(np.mean(np.square(high, dtype=np.float64), axis=1))
        total = np.sqrt(np.mean(np.square(seg.reshape(-1, self.size), dtype=np.float64), axis=1))
        return sum(self._frame(float(e), float(r), hold) for e, r in zip(loudness, total))

    # ---- one frame -------------------------------------------------------------------------

    def _frame(self, e: float, r: float, hold: bool) -> int:
        t = self.t
        end = t + self.size / self.rate
        self.t = end
        if self.floor is None:
            self.floor = max(e, MIN_FLOOR)
        thresh = self.threshold()
        loud = e >= thresh and not (t < self._shadow[0] and e < self._shadow[1])
        warm = t < WARMUP
        # (the background follows the sound: quickly down, slowly up, hardly at all while something loud goes on)
        if warm:
            self.floor += (e - self.floor) * 0.05
        elif e < self.floor:
            self.floor += (e - self.floor) * 0.1
        else:
            self.floor += (e - self.floor) * (0.0003 if loud else 0.002)
        self.floor = max(self.floor, MIN_FLOOR)
        recent = list(self._recent)
        self._recent.append(e)
        if hold or warm:
            if hold:
                self._claps, self._ev = [], None
            if loud or hold:
                self._last_loud = end
            return 0
        ev = self._ev
        if ev is None:
            if not loud:
                if len(self._claps) == 2 and t >= self._decide:
                    return self._act(t)
                return 0
            if len(self._claps) == 2:           # (something loud before the pair was allowed to count: a third clap, a voice, noise)
                self._claps = []
            base = sum(recent[:3]) / 3 if len(recent) == 4 else None
            sharp = base is not None and e >= RISE * base and base < 0.35 * thresh
            ev = self._ev = {"on": t, "quiet": t - self._last_loud, "peak": e, "hf": e / r if r > 0 else 0.0,
                             "n": 0, "low": 0, "sharp": sharp, "long": False}
        ev["n"] += 1
        if e > ev["peak"]:
            ev["peak"], ev["hf"] = e, e / r if r > 0 else 0.0
        if loud:
            self._last_loud = end
        if e < max(TAIL * ev["peak"], 0.6 * thresh):
            ev["low"] += 1
        else:
            ev["low"] = 0
        active = ev["n"] - ev["low"]
        if active > MAX_FRAMES and not ev["long"]:
            ev["long"] = True
            self._claps = []
        if ev["low"] >= END_FRAMES:
            self._ev = None
            stop = end - ev["low"] * self.size / self.rate
            self._shadow = (end + SHADOW, 0.25 * ev["peak"])
            self._burst(ev, stop)
        return 0

    def _burst(self, ev: dict, stop: float) -> None:
        """A burst of sound is over: is it a clap, and does it make a pair?"""
        valid = ev["sharp"] and not ev["long"] and ev["hf"] >= HF_SHARE
        if stop < self._cool:
            self._claps = []
            return
        if not valid:
            self._claps = []
            return
        if len(self._claps) == 2:               # (a third clap)
            self._claps = []
            return
        if len(self._claps) == 1:
            gap = ev["on"] - self._claps[0]
            if gap < MIN_GAP:                   # (an echo or a double hit, not two claps)
                self._claps = []
                return
            if gap <= MAX_GAP:
                self._claps.append(ev["on"])
                self._decide = stop + min(AFTER_MOST, max(AFTER_LEAST, 2.0 * gap))
                return
            self._claps = []
        if ev["quiet"] >= QUIET_BEFORE:
            self._claps = [ev["on"]]

    def _act(self, t: float) -> int:
        self.gap = self._claps[1] - self._claps[0]
        self._claps = []
        self._cool = t + COOLDOWN
        return 1


# ---- the part that switches the lights --------------------------------------------------------

class ClapSwitch:
    def __init__(self, manager, clock=None, wall=None):
        """`clock`: monotonic seconds, `wall`: time.time(); both only for tests."""
        self.m = manager
        self._clock = clock or time.monotonic
        self._wall = wall or time.time
        self.detector = ClapDetector()
        self.last: float | None = None          # time.time() of the last two claps heard: only in memory
        self.acted = ""                          # what the last two claps did: "on", "off" or "" (nothing could be switched)
        self._test_until = 0.0
        self._fresh = False
        self._lock = threading.RLock()

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return stored(self.m.config["settings"].get("clap"))

    def enabled(self) -> bool:
        return self.settings["on"]

    def testing(self) -> bool:
        return self._clock() < self._test_until

    def wanted(self) -> bool:
        """The microphone is wanted for this: the switch is on, or "Test" runs."""
        return self.enabled() or self.testing()

    def groups(self) -> list[str]:
        return [g["name"] for g in self.m.my_groups()]

    def has_room(self) -> bool:
        return "room" in self.m.groups_present()

    def pick(self) -> str:
        """The lights setting as saved: "room", "all" or "group:<name>". A group that is gone is the room's lights again;
        the room's lights with no room light in the house are all lights."""
        try:
            pick = clean_lights(self.settings["lights"], self.groups())
        except ValueError:
            pick = DEFAULTS["lights"]
        return "all" if pick == "room" and not self.has_room() else pick

    def configure(self, raw) -> None:
        """Setup: the switch, the lights, and "test" (listen for two minutes and only show what was heard). Saved, then applied."""
        if not isinstance(raw, dict):
            raise ValueError("Nothing to change")
        test = raw.get("test")
        saved = {k: v for k, v in raw.items() if k in ("on", "lights")}
        with self._lock:
            if saved:
                self.m.config["settings"]["clap"] = clean_settings(saved, self.m.config["settings"].get("clap"), self.groups())
                self.m.config.save_soon()
            if test is not None:
                self._test_until = self._clock() + TEST_SECONDS if test else 0.0
            if "on" in saved or test is not None:
                self._fresh = True            # (the listening thread starts the detector afresh: it is not touched from here while it runs)
        self._changed()

    def _changed(self) -> None:
        changed_alerts = getattr(getattr(self.m, "soundalerts", None), "changed", None)
        if callable(changed_alerts):
            changed_alerts()               # (the listening thread starts, or lets the microphone go)
        changed = getattr(self.m, "_changed", None)
        if callable(changed):
            changed()

    # ---- hearing ----------------------------------------------------------------------------

    def begin(self) -> None:
        """The microphone opens (again): start listening afresh."""
        self.detector.reset()

    def music(self) -> bool:
        """Does the PC play music (or does the microphone hear some)? Then nothing is a clap."""
        audio = getattr(getattr(self.m, "engine", None), "audio", None)
        try:
            if audio is not None and audio.pc_playing():
                return True
            heard = getattr(getattr(self.m, "soundalerts", None), "music_heard", None)
            return bool(callable(heard) and heard())
        except Exception:
            log.exception("clap: couldn't tell whether music plays")
            return False

    def feed(self, block) -> bool:
        """A block of microphone sound (mono, 48 kHz). True when it was two claps. What it does is `heard`."""
        if not self.wanted():
            return False
        if self._fresh:
            self._fresh = False
            self.detector.reset()
        if self.detector.feed(block, hold=self.music()):
            self.heard()
            return True
        return False

    def heard(self) -> str:
        """Two claps were heard: remember when (the time only, nothing of the sound) and, unless this is a test, switch the lights."""
        self.last = self._wall()
        log.info("Two claps heard%s", " (test)" if self.testing() else "")
        if self.testing() or not self.enabled():      # (Setup offers "Test" only while the switch is on: a test never switches anything)
            return ""
        self.acted = self.switch()
        return self.acted

    # ---- the lights -------------------------------------------------------------------------

    def switch(self) -> str:
        """The chosen lights go off when any of them is on, and on when all are off: one change like a tray click.
        "on", "off", or "" when nothing could be switched (no light, or every one is left alone)."""
        m, pick = self.m, self.pick()
        try:
            with m.cause("Clap"):
                if pick == "all":
                    if not m.targets():
                        log.info("Clap: every light is left alone")
                        return ""
                    on = not m.any_on()
                    m.remember("All on" if on else "All off")
                    m.set_power_all(on)
                elif pick == "room":
                    if all(m.devices[i].group == "pc" for i in m.targets()):      # (the room has no light that isn't left alone)
                        log.info("Clap: no room light to switch")
                        return ""
                    on = not m.group_any_on("room")
                    m.remember(f"Room lights {'on' if on else 'off'}")
                    m.set_power_group("room", on)
                else:
                    name = pick[6:]
                    on = not m.custom_any_on(name)
                    m.set_group_power(name, on)
        except ValueError as e:
            log.info("Clap: nothing switched: %s", e)
            return ""
        except Exception:
            log.exception("clap: the lights wouldn't switch")
            return ""
        log.info("Clap: %s switched %s", pick, "on" if on else "off")
        return "on" if on else "off"

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        s = self.settings
        heard = None
        if self.last is not None:
            heard = {"at": time.strftime("%H:%M", time.localtime(self.last)), "when": self.last, "recent": self._wall() - self.last < RECENT}
        mic = self._mic()
        return {"on": s["on"], "lights": self.pick(), "groups": self.groups(), "hasRoom": self.has_room(),
                "testing": self.testing(), "heard": heard, "listening": mic["listening"], "missing": mic["missing"],
                "device": mic["device"], "error": mic["error"] if self.wanted() else ""}

    def _mic(self) -> dict:
        """How the microphone that sound alerts own is doing (nothing of it is ours)."""
        alerts = getattr(self.m, "soundalerts", None)
        return {"listening": bool(getattr(alerts, "listening", False)), "missing": bool(getattr(alerts, "missing", False)),
                "device": str(getattr(alerts, "device", "") or ""), "error": str(getattr(alerts, "error", "") or "")}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        mic = self._mic()
        how = "the microphone isn't there" if mic["missing"] else f"listening with {mic['device']}" if mic["listening"] else "starting"
        return f"on ({self.pick()}, {how})"

    def tip(self) -> str:
        """A line for the tray tooltip while it is on."""
        if not self.enabled():
            return ""
        return "Clap twice: microphone missing" if self._mic()["missing"] else "Clap twice to switch the lights"
