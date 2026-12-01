"""Sound alerts in light (Setup → Automatic), for when you can't hear what happens in the house.

The doorbell, a knock, a smoke alarm, a phone, a crying baby, a barking dog, a beeping kettle or
microwave: a microphone you choose listens, Google's YAMNet (the sound classifier the light show
already uses, see genre.py) says which household sound it hears, and the lights give the same soft
pulse as for a program that wants your attention (attention.notify), in a color of its own for each
kind. An alarm pulses five times, a doorbell three. Off until you switch it on; so is every kind you
don't want. With "Color-blind friendly signals" on (signals.py) the phone's green is a bluish green
that doesn't get lost among the other kinds' reds and ambers; a color you picked is always kept.

Privacy: the sound is analyzed on this PC as it comes in and thrown away. The last second of it is
kept in memory to be analyzed and replaced twice a second; nothing is recorded, saved or sent, and
when the switch goes off the thread, the microphone and the model are let go.

How it decides (the plain part, no Windows and no model):
  - every half second the last 0.975 s of sound (what one YAMNet patch needs) is scored;
  - a kind is "heard" in a window when one of its classes scores above that class's threshold, a
    little higher while music is playing (a song has doorbells and phones in it too);
  - it fires when it is heard in a few windows in a row (2 or 3: a bark is over in two, a baby that
    cries has time for three; one window may miss it in between), never again until the sound has been gone for two seconds (one alert
    per event: an alarm that sounds for minutes pulses once) and not within 20 seconds of the last
    alert of that kind;
  - a beep that is really a smoke alarm or a ringing phone gives way to that kind.

The microphone is read on this module's own thread, only while the switch is on. soundcard sets up
Windows COM for the thread that imports it first, which must stay the audio thread of audio.py (it never
ends), so that thread lists the microphones and this one opens the one you chose; like the light
show it follows Windows' default microphone when that is what you chose.

"Clap twice to switch the lights" (clap.py) listens with the same microphone choice on this same thread:
every block read goes to it too, so the microphone is opened once however many of the two are on and is
let go when both are off. With sound alerts off but clapping on, the microphone is read for clapping only:
the model isn't loaded, and the sound is looked at for 0.1 s and thrown away. The model is loaded when
sound alerts go on and let go when they go off, whatever clapping does. This thread also tells clapping
whether the microphone hears music (the model's Music class), so two claps in a song don't count.
"""

from __future__ import annotations

import csv
import logging
import threading
import time
from dataclasses import dataclass

import numpy as np

from . import signals
from .attention import clean_lights, telling
from .audio import DEFAULT_MIC, FOLLOW_SECONDS, RATE
from .genre import _ANTI_ALIAS, CLASS_MAP, MODEL, SR, load_yamnet, to_16k
from .lockkeys import clean_color

log = logging.getLogger(__name__)

# ---- the numbers ------------------------------------------------------------------------------

WINDOW = 15600               # samples at 16 kHz: 0.975 s, one YAMNet patch
HOP = 8000                   # ... scored every half second
READ = 4800                  # frames read from the microphone at a time (0.1 s at 48 kHz)
CHUNK = HOP * (RATE // SR)   # 48 kHz samples in one hop
QUIET = 20.0                 # seconds after an alert before the same kind can alert again
GONE = 4                     # windows (2 s) without the sound before it counts as over
MISSES = 1                   # windows in a streak that may miss the sound (a gap between beeps, a breath between cries)
SILENT = 5e-4                # RMS below this is no sound at all: no scoring
TARGET, MAX_GAIN = 0.1, 8.0    # sound is brought to this level (RMS), a quiet room by 18 dB at most: the model learned from sound at everyday levels
MUSIC_AT, MUSIC_EXTRA = 0.6, 0.2   # while this much music plays, every threshold except the alarm's is this much higher
MISSING_WAIT = 2.0           # seconds between two looks for a microphone that isn't there
MUSIC_WAIT = 2.0             # seconds a window that sounded like music keeps clapping from acting (clap.py)


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    classes: tuple[tuple[str, float], ...]     # (AudioSet class, the score it must reach)
    windows: int                                # windows in a row it must be heard in
    rounds: int                                 # pulses of the lights
    color: str                                  # #rrggbb
    on: bool                                    # switched on when you first turn the feature on
    music_proof: bool = False                   # the music guard doesn't apply (an alarm is an alarm)


KINDS: tuple[Kind, ...] = (
    Kind("alarm", "Smoke or fire alarm", (("Smoke detector, smoke alarm", 0.35), ("Fire alarm", 0.35)), 2, 5, "#ff2a2a", True, True),
    Kind("baby", "Baby crying", (("Baby cry, infant cry", 0.40),), 3, 3, "#ff8fc0", True),
    Kind("phone", "Phone ringing", (("Telephone bell ringing", 0.40), ("Ringtone", 0.40)), 3, 3, "#25d366", True),
    Kind("doorbell", "Doorbell", (("Doorbell", 0.30), ("Ding-dong", 0.30)), 2, 3, "#ffb000", True),
    Kind("knock", "Knocking", (("Knock", 0.35),), 2, 2, "#ff8c00", True),
    Kind("dog", "Dog barking", (("Bark", 0.40),), 2, 2, "#2d9cff", False),
    Kind("beep", "Beep or timer", (("Beep, bleep", 0.35), ("Microwave oven", 0.40)), 2, 2, "#ffffff", False),
)
BY_KEY = {k.key: k for k in KINDS}
YIELDS = {"beep": ("alarm", "phone")}      # a kind that gives way to another one that is heard in the same window

DEFAULTS = {"on": False, "mic": DEFAULT_MIC, "lights": "", "kinds": {}}
UNKNOWN = "That isn't a kind of sound"


# ---- the settings -----------------------------------------------------------------------------

def kind_settings(raw) -> dict[str, dict]:
    """{key: {"on", "color"}} for every kind: what is saved, and the kind's own for what isn't (or is damaged).
    A kind that shows on lights of its own also has "lights" (the same values as the general one, and "all" for
    every light); without it a kind uses the general choice ("Same as the others")."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for kind in KINDS:
        one = raw.get(kind.key)
        one = one if isinstance(one, dict) else {}
        try:
            color = clean_color(one.get("color")) or kind.color
        except ValueError:
            color = kind.color
        out[kind.key] = {"on": bool(one["on"]) if "on" in one else kind.on, "color": color}
        own = one.get("lights")
        if isinstance(own, str) and own.strip():
            out[kind.key]["lights"] = own.strip()
    return out


def clean_kind_lights(value, groups: list[str], light_ids) -> str:
    """A kind's own lights as saved: "" for "Same as the others", "all" for every light, else "group:<name>" or
    "light:<id>". Raises ValueError for a group or light that isn't there."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    if not isinstance(value, str):
        raise ValueError("Choose a light or group from the list")
    return clean_lights(value, groups, light_ids) or "all"


def clean_settings(raw, current: dict, groups: list[str], light_ids) -> dict:
    """The saved setting with `raw` (any of "on", "mic", "lights", "kinds") put over `current`, checked.
    Raises ValueError for what can't be: a kind that doesn't exist, a color, a group or a light (also a kind's own)."""
    if not isinstance(raw, dict):
        raise ValueError("Nothing to change")
    cur = current if isinstance(current, dict) else {}
    out = {"on": bool(cur.get("on")), "mic": str(cur.get("mic") or DEFAULT_MIC)[:300],
           "lights": str(cur.get("lights") or ""), "kinds": kind_settings(cur.get("kinds"))}
    if "on" in raw:
        out["on"] = bool(raw["on"])
    if "mic" in raw:
        out["mic"] = str(raw["mic"] or DEFAULT_MIC).strip()[:300] or DEFAULT_MIC
    if "lights" in raw:
        out["lights"] = clean_lights(raw["lights"], groups, light_ids)
    kinds = raw.get("kinds") or {}
    if not isinstance(kinds, dict):
        raise ValueError("Choose on or off, and a color")
    for key, one in kinds.items():
        if key not in BY_KEY:
            raise ValueError(UNKNOWN)
        if not isinstance(one, dict):
            raise ValueError("Choose on or off, and a color")
        if "on" in one:
            out["kinds"][key]["on"] = bool(one["on"])
        if "color" in one:
            color = clean_color(one["color"])
            out["kinds"][key]["color"] = color or BY_KEY[key].color
        if "lights" in one:
            own = clean_kind_lights(one["lights"], groups, light_ids)
            if own:
                out["kinds"][key]["lights"] = own
            else:
                out["kinds"][key].pop("lights", None)
    return out


def stored(raw) -> dict:
    """What is saved, read leniently (a damaged value is the default): never raises."""
    raw = raw if isinstance(raw, dict) else {}
    lights = raw.get("lights")
    return {"on": bool(raw.get("on")), "mic": str(raw.get("mic") or DEFAULT_MIC)[:300],
            "lights": lights if isinstance(lights, str) else "", "kinds": kind_settings(raw.get("kinds"))}


# ---- the pure part ----------------------------------------------------------------------------

_names: list[str] | None = None


def class_names() -> list[str]:
    """YAMNet's 521 class names, in the model's order (read from its class map once)."""
    global _names
    if _names is None:
        with open(CLASS_MAP, newline="", encoding="utf-8") as f:
            _names = [row["display_name"] for row in csv.DictReader(f)]
    return _names


def class_ids(names: list[str]) -> dict[str, list[tuple[int, float]]]:
    """Per kind: the (index in the model's scores, threshold) of every class it listens for.
    KeyError when a class isn't in the list."""
    index = {name: i for i, name in enumerate(names)}
    return {k.key: [(index[name], thr) for name, thr in k.classes] for k in KINDS}


def heard(scores, ids: dict[str, list[tuple[int, float]]], music: int | None = None) -> set[str]:
    """The kinds heard in one window's scores: one class above its threshold (a bit above, with music
    playing, unless the kind is music proof), and a kind that yields to another one that is heard."""
    extra = MUSIC_EXTRA if music is not None and float(scores[music]) >= MUSIC_AT else 0.0
    found = {key for key, classes in ids.items()
             if any(float(scores[i]) >= thr + (0.0 if BY_KEY[key].music_proof else extra) for i, thr in classes)}
    return {key for key in found if not any(other in found for other in YIELDS.get(key, ()))}


class Tracker:
    """Which kinds fire, window after window. One alert per event: a kind fires when it has been heard in
    `windows` windows in a row, not while the same sound goes on (until it was gone for GONE windows)
    and not within `quiet` seconds of its last alert (an event that starts then is let go by)."""

    def __init__(self, quiet: float = QUIET):
        self.quiet = quiet
        self.reset()

    def reset(self, keep_last: bool = False) -> None:
        """Forget what was heard. `keep_last`: but not when each kind last alerted (a microphone that
        starts again must not lift the limit of one alert per kind in 20 seconds)."""
        self._streak: dict[str, int] = {}
        self._gone: dict[str, int] = {}
        self._held: set[str] = set()
        self._last: dict[str, float] = {} if not keep_last else getattr(self, "_last", {})

    def update(self, hits: set[str], enabled, now: float) -> list[str]:
        fired = []
        for kind in KINDS:
            key = kind.key
            if key not in enabled:
                self._streak[key], self._gone[key] = 0, 0
                self._held.discard(key)
                continue
            if key in hits:
                self._gone[key] = 0
                self._streak[key] = self._streak.get(key, 0) + 1
                if self._streak[key] >= kind.windows and key not in self._held:
                    self._held.add(key)
                    last = self._last.get(key)
                    if last is None or not 0 <= now - last < self.quiet:
                        self._last[key] = now
                        fired.append(key)
            else:
                self._gone[key] = self._gone.get(key, 0) + 1
                if self._gone[key] > MISSES:        # (one window that misses it, between two beeps or two breaths, is not the end)
                    self._streak[key] = 0
                if self._gone[key] >= GONE:
                    self._held.discard(key)
        return fired


def leveled(wave: np.ndarray) -> np.ndarray | None:
    """The window at a normal level for the model (a quiet room lifted by 18 dB at most), or None when it is silence."""
    rms = float(np.sqrt(np.mean(np.square(wave, dtype=np.float64)))) if wave.size else 0.0
    if rms < SILENT or not np.isfinite(rms):      # (silence, or a driver that hands out NaN or infinity: nothing to score)
        return None
    return np.clip(wave * min(MAX_GAIN, TARGET / rms), -1.0, 1.0).astype(np.float32)


class Resampler:
    """48 kHz mono in, 16 kHz mono out, block after block, the same filter as the light show's
    (genre.to_16k) with the end of the last block carried over so the blocks join."""

    def __init__(self):
        self._tail = np.zeros(len(_ANTI_ALIAS) - 1, dtype=np.float32)

    def push(self, block: np.ndarray) -> np.ndarray:
        """`block` must be a multiple of three samples long."""
        both = np.concatenate([self._tail, block.astype(np.float32, copy=False)])
        self._tail = both[len(both) - len(self._tail):]
        return to_16k(both)


# ---- the microphone ---------------------------------------------------------------------------

class SoundcardInput:
    """A microphone for the thread that listens: what `Opener` hands out. record(frames) gives mono
    48 kHz float samples. Nothing here keeps any sound."""

    def __init__(self, sc, mic, audio, source: str):
        self._sc, self.mic, self._audio, self.source = sc, mic, audio, source
        self.name, self.id = str(mic.name), str(mic.id)
        self._checked = time.monotonic()

    def open(self):
        return _Recorder(self.mic.recorder(samplerate=RATE, blocksize=READ))

    def still_right(self) -> bool:
        """False once it is unplugged, or Windows' default is another one and that is what we follow."""
        if time.monotonic() - self._checked < FOLLOW_SECONDS:
            return True
        self._checked = time.monotonic()
        now = self._audio.microphones()
        return self.id in {m["id"] for m in now["inputs"]} and (self.source != DEFAULT_MIC or now["default"] == self.id)


class _Recorder:
    def __init__(self, ctx):
        self._ctx, self._rec = ctx, None

    def __enter__(self):
        self._rec = self._ctx.__enter__()
        return self

    def __exit__(self, *exc):
        return self._ctx.__exit__(*exc)

    def record(self, frames: int) -> np.ndarray:
        data = np.asarray(self._rec.record(numframes=frames), dtype=np.float32)
        return data.mean(axis=1) if data.ndim == 2 else data


def open_soundcard(audio, source: str):
    """The microphone `source` means ("default": Windows' default; else an id), or None when it isn't there.
    The audio thread lists them (and so is the one that set up soundcard's COM)."""
    import soundcard as sc

    found = audio.microphones()
    wanted = found["default"] if source == DEFAULT_MIC else source
    mic = next((m for m in sc.all_microphones(include_loopback=False) if str(m.id) == wanted), None) if wanted else None
    return SoundcardInput(sc, mic, audio, source) if mic is not None else None


def load_scorer():
    """The model, ready: scores(16 kHz wave) -> one score per class. Raises when it isn't there."""
    if not (MODEL.is_file() and CLASS_MAP.is_file()):
        raise FileNotFoundError("AI model not found")
    return load_yamnet().scores


# ---- the listener -----------------------------------------------------------------------------

class SoundAlerts:
    def __init__(self, manager, scorer=None, opener=None, clock=None):
        """`scorer`: () -> scores(wave16), `opener`: (source) -> an input or None; both only for tests."""
        self.m = manager
        self._load = scorer or load_scorer
        self._opener = opener or (lambda source: open_soundcard(manager.engine.audio, source))
        self._clock = clock or time.monotonic
        self.tracker = Tracker()
        self.last: tuple[str, float] | None = None      # (the kind, time.time()) of the last alert: only in memory
        self.listening = False      # the microphone is open
        self.missing = False        # the microphone isn't there
        self.device = ""
        self.error = ""
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._model: tuple | None = None      # (scorer, class ids, the index of "Music"): loaded while sound alerts are on
        self._model_failed = False
        self._music_seen = (0.0, False)       # (self._clock() of the last window scored, it was music)
        self._clap_failed = False

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return stored(self.m.config["settings"].get("sound_alerts"))

    def enabled(self) -> bool:
        return self.settings["on"]

    def enabled_kinds(self) -> set[str]:
        return {k for k, v in self.settings["kinds"].items() if v["on"]}

    def pick(self) -> str:
        """The lights setting as saved, or "" (all) when it names something that isn't there any more (a light you
        hid is not there either: the window doesn't offer it, so it must not pulse)."""
        try:
            return clean_lights(self.settings["lights"], [g["name"] for g in self.m.my_groups()], self.m.visible_ids())
        except ValueError:
            return ""

    def kind_pick(self, key: str) -> tuple[str, bool]:
        """(the lights setting a kind shows on, its own choice is gone). The kind's own choice when it has one
        and it is still there; else the general one ("Same as the others"). The flag is True when the kind's
        own group or light was removed, so it fell back to the general choice."""
        own = self.settings["kinds"][key].get("lights", "")
        if not own:
            return self.pick(), False
        if own == "all":
            return "", False
        try:
            return clean_lights(own, [g["name"] for g in self.m.my_groups()], self.m.visible_ids()), False
        except ValueError:
            return self.pick(), True

    def lights(self, key: str | None = None) -> list[str] | None:
        """The ids to hand attention.notify for a kind (or, without one, the general choice): None is every light."""
        pick = self.pick() if key is None else self.kind_pick(key)[0]
        if pick.startswith("group:"):
            return list(self.m.group_lights(pick[6:]))
        if pick.startswith("light:"):
            return [pick[6:]]
        return None

    def configure(self, raw) -> None:
        """Setup: change any of the switch, the microphone, the lights and the kinds. Saved, then applied."""
        with self._lock:
            groups = [g["name"] for g in self.m.my_groups()]
            self.m.config["settings"]["sound_alerts"] = clean_settings(
                raw, self.m.config["settings"].get("sound_alerts"), groups, self.m.devices)
            self.m.config.save_soon()
        self.changed()

    # ---- starting and stopping ---------------------------------------------------------------

    def start(self) -> None:
        """Called when the app starts."""
        self.changed()

    def clap_wanted(self) -> bool:
        """Does "Clap twice to switch the lights" (clap.py) need the microphone? (Its switch is on, or its test runs.)"""
        clap = getattr(self.m, "clap", None)
        return clap is not None and clap.wanted()

    def music_heard(self) -> bool:
        """Did the last window of sound sound like music? (For clapping: two claps in a song are drums.)"""
        at, yes = self._music_seen
        return yes and self._clock() - at < MUSIC_WAIT

    def changed(self) -> None:
        """The switch (or the microphone) changed: listen, or let everything go."""
        if self._stop.is_set():
            return
        with self._lock:
            if not (self.enabled() or self.clap_wanted()):
                if self._thread is None:
                    self.tracker.reset()
                self.error = ""
                return                      # (a running thread sees the switches are off and lets go itself)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="sound-alerts", daemon=True)
                self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2)

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _wanted(self) -> bool:
        """Is there a reason to listen: sound alerts with a model that works, or clapping."""
        if self._stop.is_set():
            return False
        return (self.enabled() and not self._model_failed) or self.clap_wanted()

    def _sync_model(self) -> None:
        """The model is there while sound alerts are on, and let go when they go off (clapping needs none)."""
        if self.enabled():
            if self._model is None and not self._model_failed:
                try:
                    scorer = self._load()
                    names = class_names()
                    self._model = (scorer, class_ids(names), names.index("Music"))
                    self.error = ""
                    log.info("Sound alerts on")
                except Exception as e:
                    log.warning("Sound alerts unavailable: %s", e)
                    self._model_failed = True
                    self.error = "AI model not found" if isinstance(e, FileNotFoundError) else "Sound alerts unavailable"
        else:
            if self._model is not None:
                self._model = None
                self.tracker.reset()
                self._music_seen = (0.0, False)
                log.info("Sound alerts off: the model is let go")
            if self._model_failed:
                self._model_failed, self.error = False, ""

    def _run(self) -> None:
        thread = threading.current_thread()
        self._model, self._model_failed = None, False
        self._sync_model()
        if not self._wanted():              # (the model isn't there and nothing else needs the microphone)
            self._end(thread)
            return
        retry, failed = 2.0, ""
        try:
            while self._wanted():
                try:
                    self._listen_once()
                except Exception as e:
                    # (a microphone that is pulled out while it is read, a model that fails: say so once, and
                    # try again ever more calmly, so a thread that has died doesn't leave you without alerts)
                    self.listening = False
                    if str(e) != failed:
                        log.exception("sound alerts: listening failed, trying again")
                        failed, retry = str(e), 2.0
                    else:
                        retry = min(30.0, retry * 1.5)
                    self.error = "Listening stopped: see the log"
                    self._sleep(retry)
        finally:
            self._end(thread)
            log.info("Listening off: the microphone and the model are let go")

    def _end(self, thread) -> None:
        with self._lock:
            self.listening, self.device = False, ""
            self.tracker.reset()
            self._model, self._music_seen = None, (0.0, False)
            if self._thread is thread:
                self._thread = None
        # (switched on again between the check and here: start again)
        if self._wanted() and self._thread is None and not self.error:
            self.changed()

    def _clap_feed(self, block: np.ndarray) -> None:
        """The block just read also goes to clapping (clap.py), when that is on: the same microphone, read once."""
        clap = getattr(self.m, "clap", None)
        if clap is None or not clap.wanted():
            return
        try:
            clap.feed(block)
            self._clap_failed = False
        except Exception:
            if not self._clap_failed:          # (said once: this runs ten times a second)
                log.exception("clap: listening for claps failed")
            self._clap_failed = True

    def _listen_once(self) -> None:
        source = self.settings["mic"]
        mic = self._opener(source)
        if mic is None:
            # Gone (unplugged, or none at all): say so and wait for it. Never switch to another one.
            if not self.missing:
                log.info("The microphone for sound alerts and clapping isn't there")
            self.missing, self.listening = True, False
            self._sleep(MISSING_WAIT)
            return
        self.missing, self.device = False, mic.name
        log.info("Listening for sounds with %s", mic.name)
        resampler, pending, ring = Resampler(), np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)
        self.tracker.reset(keep_last=True)
        clap = getattr(self.m, "clap", None)
        if clap is not None:
            clap.begin()
        with mic.open() as rec:
            self.listening = True
            if not self._model_failed:
                self.error = ""
            while self._wanted() and self.settings["mic"] == source:
                block = rec.record(READ)
                self._clap_feed(block)
                self._sync_model()
                model = self._model
                if model is None:           # (clapping only: the sound is looked at and gone, nothing waits for a model)
                    pending, ring, resampler = pending[:0], ring[:0], Resampler()
                else:
                    pending = np.concatenate([pending, block])    # (the only place sound is kept: a second of it)
                    while len(pending) >= CHUNK:
                        chunk, pending = pending[:CHUNK], pending[CHUNK:]
                        ring = np.concatenate([ring, resampler.push(chunk)])[-WINDOW:]
                        if len(ring) >= WINDOW:
                            self.window(ring, *model, self._clock())
                if not mic.still_right():
                    break
        self.listening = False

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while self._wanted() and time.monotonic() < end:
            time.sleep(0.1)

    def window(self, wave16: np.ndarray, scorer, ids, music, now: float) -> list[str]:
        """One window of sound (16 kHz mono) scored; the alerts it brings. Returns the kinds that fired."""
        enabled = self.enabled_kinds()
        if not enabled:
            return []
        level = leveled(wave16)
        scores = scorer(level) if level is not None else None
        if scores is not None and music is not None:
            self._music_seen = (now, float(scores[music]) >= MUSIC_AT)      # (clapping asks: two claps in a song are drums)
        hits = heard(scores, ids, music) if scores is not None else set()
        fired = self.tracker.update(hits, enabled, now)
        for key in fired:
            self.alert(key)
        return fired

    # ---- the lights ---------------------------------------------------------------------------

    def shown_color(self, key: str) -> str:
        """The color of a kind's pulse: the one saved, except that a phone still in its own green is
        a bluish green with "Color-blind friendly signals" on (green sits among the reds and ambers of
        the other kinds). A color you picked yourself is never changed."""
        color = self.settings["kinds"][key]["color"]
        if key == "phone" and signals.active(self.m) and color.lower() == BY_KEY[key].color.lower():
            return signals.hex_color("sound_phone", {signals.SETTING: True})
        return color

    def alert(self, key: str) -> int:
        """An alert: remember it (the name and the time, nothing of the sound) and pulse the lights.
        How many lights pulse; 0 when none can (they're off or left alone, or the light show has them)."""
        kind, color = BY_KEY[key], self.shown_color(key)
        self.last = (key, time.time())
        log.info("Sound alert: %s", kind.label)
        quiet = getattr(self.m, "quiet", None)
        if quiet is not None and quiet.holds("sound:" + key):
            log.info("Sound alert %s held back by quiet hours", key)       # (not shown later either)
            return 0
        try:
            with telling(f"Sound alert: {kind.label}", "Sound alerts"):
                return self.m.attention.notify(color, self.lights(key), kind.rounds)
        except ValueError as e:
            log.info("Sound alert %s not shown: %s", key, e)
            return 0
        except Exception:
            log.exception("sound alert: the lights wouldn't pulse")
            return 0

    def test(self, key: str) -> int:
        """Setup → Test: the pulse of one kind, whether or not the switch is on. ValueError when no light can show it."""
        if key not in BY_KEY:
            raise ValueError(UNKNOWN)
        with telling(f"Sound alert: {BY_KEY[key].label}", "Try it in Setup"):
            return self.m.attention.notify(self.shown_color(key), self.lights(key), BY_KEY[key].rounds)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        s = self.settings
        last = None
        if self.last is not None:
            last = {"kind": self.last[0], "label": BY_KEY[self.last[0]].label,
                    "at": time.strftime("%H:%M", time.localtime(self.last[1])), "when": self.last[1]}
        return {"on": s["on"], "mic": s["mic"], "lights": self.pick(), "listening": self.listening,
                "missing": self.missing, "device": self.device, "error": self.error, "last": last,
                "groups": [g["name"] for g in self.m.my_groups()],
                "kinds": [{"key": k.key, "label": k.label, "on": s["kinds"][k.key]["on"], "color": self.shown_color(k.key),
                           "rounds": k.rounds, **self._own_lights(k.key)} for k in KINDS]}

    def _own_lights(self, key: str) -> dict:
        """For the window: the kind's own lights ("" is "Same as the others", also when its own are gone) and
        whether they are gone. Nothing for a kind that has none."""
        own = self.settings["kinds"][key].get("lights", "")
        if not own:
            return {}
        gone = self.kind_pick(key)[1]
        return {"lights": "" if gone else own, "lightsGone": gone}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        on = [BY_KEY[k].label.lower() for k in BY_KEY if k in self.enabled_kinds()]
        mic = "the microphone isn't there" if self.missing else f"listening with {self.device}" if self.listening else "starting"
        return f"on ({len(on)} kinds, {mic}" + (f", {self.error}" if self.error else "") + ")"

    def tip(self) -> str:
        """A line for the tray tooltip while it is on."""
        if not self.enabled():
            return ""
        return "Sound alerts: microphone missing" if self.missing else "Sound alerts on"
