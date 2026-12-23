"""Owns every device, its desired state and the presets, and runs the background threads."""

from __future__ import annotations

import contextlib
import copy
import datetime
import hashlib
import logging
import re
import threading
import time
from typing import Callable, NamedTuple

from . import apploopback, genre_install
from .audio import DEFAULT_MIC, clean_source
from .config import Config, preset_is_yours
from .devices import asrock_gpu, dmx, qmk_keyboard, wled
from .automations import Automations, clean_app_looks
from .away import Away
from .battery import BatteryEase
from .idledim import IdleDim
from .drops import DropLog
from .lockkeys import LockKeys
from .signalkeys import SignalKeys
from .micmute import MicMute
from .busy import Busy
from .nanotouch import CHOICES as NANO_CHOICES, NanoTouch
from .netwatch import NetWatch
from .rainwatch import RainWatch
from .airwatch import AirWatch
from .volume import VolumeKeys
from .timerkeys import TimerKeys
from .hotkeyglow import HotkeyGlow
from .gamekeys import GameKeys
from .attention import Attention
from .clap import ClapSwitch
from .sound_alerts import SoundAlerts
from .cycle import PresetCycle
from .breathe import BreatheTimer
from .newyear import NewYearCountdown
from .countdown import Countdown
from .focus import FocusTimer
from .night import NightLimit
from .oktowake import OkToWake
from .quiet import QuietHours
from .reminders import Reminders
from .presence import Presence
from . import hotkeys, presetcode, schedule_dates, wallpaper as wallpaper_look
from .wallpaper import WallpaperFollow
from .timer import SleepTimer
from .wake import WakeUp, wake_minutes
from .glide import PresetGlide, CHOICES as GLIDE_CHOICES
from .games import Games
from . import obs
from .mqtt import HomeAssistant
from .obs import ObsWatcher
from .devices.base import COLOR_ORDERS, GLIDES, MAX_FLOOR, WARMTH_RANGE, Device
from .devices.discovery import Discovery
from .devices.hub import Hub, NotPairedError
from .devices.openrgb_dev import OpenRGBProvider
from .devices.razer_chroma import RazerChroma
from .devices.steelseries import SteelSeriesProvider
from .devices.registry import Found, drivers
from .colors import RGB, hex_to_rgb, scale
from . import follow, overview, paintkeys
from .effects import EFFECTS, _rgb, blend
from .engine import EffectEngine
from .show import SLOW_FPS, stage_spans
from .sun import SUN
from .state import LightState

log = logging.getLogger(__name__)

UNDO_STEPS = 10                  # how many big changes Undo can go back through (in memory: a restart starts fresh)
CHANGE_LOG = 30                  # how many changes "Why did my lights change?" remembers (in memory only)
CHANGE_MERGE = 2.0               # seconds: the same change by the same cause again (a slider drag) is one entry
PULSE_MERGE = 60.0               # seconds: the same pulse or signal by the same cause again is one entry (see note())
PULSE_KEEP = 10                  # pulses and signals the list keeps at most, so a program that keeps flashing can't push the real changes out
PULSE_FRESH = 60.0               # seconds a pulse or signal is newer news than the last real change on Home (see last_change())


class Step(NamedTuple):
    """One change Undo can take back: the lights (and the preset) from before it, what the change
    was in a few words, when, and a number to pick it by."""
    looks: dict
    preset: str
    what: str
    at: float
    id: int

BLUETOOTH_SYNC_MS = 200          # a typical Bluetooth delay (SBC/AAC: 150-250 ms)
SYNC_MIN_MS, SYNC_MAX_MS = -100, 400
SCHEDULE_ACTIONS = ("off", "on", "show", "wake:15", "wake:30", "wake:45",
                    "sleep:15", "sleep:30", "sleep:45", "sleep:60")     # (and "preset:<name>")
MAX_GROUPS, GROUP_NAME = 12, 24      # your own groups of lights: how many, and the longest name


def is_network(dev: Device) -> bool:
    """A light the app reaches over the network (any brand in the driver registry)."""
    return dev.kind in drivers()


def friendly_error(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    if "timed out" in text or isinstance(exc, TimeoutError):
        return "Not responding"
    if "refused" in text.lower() or "unreachable" in text.lower() or "No route" in text:
        return "Unreachable"
    return text[:120]


class DeviceWorker:
    """Applies the latest desired state to one device, dropping intermediate ones (slider drags).

    On lights that can take many quick updates (`device.fades`: OpenRGB, the keyboard, DMX: local,
    a frame in a few milliseconds), a new color, a new brightness, switching on or off glides over
    FADE seconds instead of jumping: a preset slides into place. A change that comes right after
    another one (a slider or the color wheel being dragged) is shown at once, so the light keeps up
    with your hand; so is anything submitted with instant=True (Find a light's flashes). Effects
    and the lights' own effects are never faded: they move by themselves."""

    FADE = 0.35        # seconds a change glides over (the device's own `glide` wins: "How lights change")
    QUICK = 0.25       # a change this soon after the last one is part of a drag: no glide

    def __init__(self, device: Device, on_error, on_applied=None, hold=None):
        self.device = device
        self.on_error = on_error
        self.hold = hold                    # () -> True while nothing may be sent (Windows is shutting down and the lights were switched off)
        self.on_applied = on_applied        # called when a state is on the light (the effects engine wakes: a look may have started)
        self._pending: LightState | None = None
        self._instant = False
        self._last_submit = float("-inf")
        self._shown: RGB | None = None      # what a solid light shows now (None: an effect, or not known)
        self._working = False
        self._stopped = False
        self._cv = threading.Condition()
        threading.Thread(target=self._run, name=f"worker:{device.id}", daemon=True).start()

    def stop(self) -> None:
        """The light is gone (forgotten, or its fixture patched anew): let the thread end, instead of
        waiting forever for a state that never comes. What's being applied now still finishes."""
        with self._cv:
            self._stopped = True
            self._pending = None
            self._cv.notify()

    def submit(self, state: LightState, instant: bool = False) -> None:
        with self._cv:
            if self._stopped or (self.hold is not None and self.hold()):
                return                      # (the light is gone, or Windows is shutting down: nothing is sent to it any more)
            now = time.monotonic()
            self._instant = instant or now - self._last_submit < self.QUICK
            self._last_submit = now
            self._pending = state
            self._cv.notify()

    @property
    def busy(self) -> bool:
        """A state is waiting or being applied."""
        return self._working or self._pending is not None

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._pending is None:
                    if self._stopped:
                        return
                    self._cv.wait()
                self._working = True
                state, self._pending, instant = self._pending, None, self._instant
            try:
                if not self.device.online:   # (an offline one gets its state again when it reconnects)
                    self._shown = None
                    continue
                target = solid(state, self.device.cap, self.device.plain_only)
                self.device.moment = 0.0 if instant else self.device.glide   # (lights that glide by themselves)
                if not instant and getattr(self.device, "fades", False) and self.device.glide > 0 \
                        and self._shown is not None and target is not None and target != self._shown:
                    if not self._glide(self._shown, target, state):
                        continue           # a newer state came: it glides on from where this one is
                self.device.apply(state)
                self._shown = target
                if self.on_applied:
                    self.on_applied()
            except Exception as e:
                self._shown = None
                self.on_error(self.device, e)
            finally:
                self._working = False

    def _glide(self, start: RGB, end: RGB, state: LightState) -> bool:
        """Steps from `start` to `end` at the light's own pace. False when a newer state arrived
        on the way (self._shown is then where the glide got to)."""
        dev = self.device
        fade = dev.glide if dev.glide != Device.glide else self.FADE    # (at the usual glide: the worker's own FADE)
        steps = max(2, round(fade * min(dev.max_fps, 30)))
        full = state.patched({"on": True, "mode": "color", "brightness": 100})
        colors = blend(start, end, [(k / steps) ** 2 * (3 - 2 * k / steps) for k in range(1, steps)])
        for rgb in _rgb(colors):
            with dev.lock:
                dev._stop_stream()
                dev.show_plain(dev.balanced(rgb), full, level=state.brightness if dev.cap is None else min(state.brightness, dev.cap))   # (the brightness is in the color already; the keys of lockkeys.py keep theirs)
            self._shown = rgb
            with self._cv:
                if self._pending is None:
                    self._cv.wait(fade / steps)
                if self._pending is not None:
                    return False
        return True


def solid(state: LightState, cap: int | None = None, plain: bool = False) -> RGB | None:
    """What a light in this state shows on every LED (off is black), or None for an effect.
    `cap`: the night limit's ceiling (night.py), which Device.apply keeps to as well."""
    if not state.on or cap == 0:
        return (0, 0, 0)
    if plain:
        state = state.plain()                    # (moving looks paused on battery: battery.py)
    if state.mode != "color" or state.pulse:     # (a pulsing color is streamed, not solid)
        return None
    brightness = state.brightness if cap is None else min(state.brightness, cap)
    return scale(hex_to_rgb(state.color), brightness / 100)


_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class DeviceManager:
    def __init__(self, config: Config):
        self.config = config
        self.lock = threading.RLock()
        self.devices: dict[str, Device] = {}
        self.hubs: dict[str, Hub] = {}         # bridges with many lights: Hue, Home Assistant, DMX
        self.states: dict[str, LightState] = {}
        self.workers: dict[str, DeviceWorker] = {}
        self.listeners: list[Callable[[], None]] = []
        self.signal_listeners: list[Callable[[], None]] = []     # told when a signal's state changed (signal_changed)
        self.revision = 0
        self._applied: set[str] = set()      # devices we have pushed a state to this session
        self._touches: dict[str, int] = {}   # how often each light was changed (away.py)
        self._identifying: set[str] = set()  # lights that are flashing so you can find them
        self.lights_off_for_shutdown = False  # Windows is shutting down and the lights were switched off for it (lights_off_now): nothing may light them again
        self._white: dict[str, LightState] = {}   # lights showing a plain white (or a test color) while their Balance window is open
        self._tests: dict[str, threading.Event] = {}   # lights running the color test (set: stop it)
        self._test_step: dict[str, str] = {}      # which color of the test each of them shows right now
        self._preset_step: dict | None = None      # the preset you saved over or deleted last (undo_preset)
        self._steps: list[Step] = []         # Undo: the last big changes by hand, oldest first (see remember())
        self._redo: list[tuple[dict, str, Step]] = []   # Redo: what Undo took back, the one to redo first on top
        self._step_seq = 0
        self._origin = threading.local()     # who is changing the lights ("From your phone"), for the words of a step
        self._cause = threading.local()      # what is changing them ("Phone", "Schedule 23:00"), for the log of changes
        self._switched_off: dict = {}        # what "What's switched on" switched off, as it was (in memory only)
        self._switch_lock = threading.Lock()     # one switch at a time (a double click); not self.lock: the setters save
        self._said = threading.local()       # the words of the change in progress ("Preset Cozy"), when the caller knows them
        self._changes: list[dict] = []       # the last changes, oldest first: {"at", "what", "by"}, "step" (the Undo step it is, see remember()), and for a pulse or signal "kind" and "lights" (see change_log())
        self._connecting: set[str] = set()
        self.drops = DropLog()               # how often each light stopped answering in the last 24 hours (drops.py)
        self.force_on = False               # set when started with Windows: lights come on
        self._forced: set[str] = set()
        self._stop = threading.Event()
        self.openrgb = OpenRGBProvider(config["openrgb"], self._on_openrgb_change, config.save_soon)
        self.razer = RazerChroma(config["razer"], self._on_razer_change, config.save_soon)   # (Razer Synapse: devices/razer_chroma.py)
        self._razer_up: set[str] = set()      # Razer lights this session that answered and got their look
        self.steelseries = SteelSeriesProvider(config["steelseries"], self._on_steelseries_change, config.save_soon)   # (SteelSeries GG's GameSense, beta)
        self.discovery = Discovery(self._on_discovered)
        self.locks = LockKeys(self)        # Caps Lock and the like on per-key keyboards (lockkeys.py)
        self.micmute = MicMute(self)       # the muted microphone in a key or a light (micmute.py)
        self.signalkeys = SignalKeys(self)   # busy, no internet, rain and a low battery on keys of a per-key keyboard (signalkeys.py)
        self.busy = Busy(self)             # one light that is red while you say you are busy, in front of the internet and rain lights (busy.py)
        self.nanotouch = NanoTouch(self)   # touch actions on Nanoleaf panels: a tap, a double tap or a swipe does something (nanotouch.py)
        self.netwatch = NetWatch(self)     # one light that is a dim warning color while the PC has no internet (netwatch.py)
        self.airwatch = AirWatch(self)     # one light that is a soft color while the air outside is poor (airwatch.py)
        self.rainwatch = RainWatch(self)   # one light that is a soft blue while rain is on the way (rainwatch.py)
        self.volume = VolumeKeys(self)     # the volume on the number keys when it changes (volume.py)
        self.timerkeys = TimerKeys(self)   # the focus and sleep timers on the F-keys (timerkeys.py)
        self.hotkeyglow = HotkeyGlow(self)   # your Glowstage hotkeys light up while you hold their modifiers (hotkeyglow.py)
        self.gamekeys = GameKeys(self)       # W, A, S and D (and more) glow while a game is on (gamekeys.py)
        self.attention = Attention(self)   # a soft pulse when a program flashes its taskbar button (attention.py)
        self.soundalerts = SoundAlerts(self)   # the doorbell, a smoke alarm, a crying baby as a pulse of light (sound_alerts.py)
        self.clap = ClapSwitch(self)           # two claps switch the lights, heard on the same microphone and thread as sound alerts (clap.py)
        self.engine = EffectEngine(self)
        self.engine.audio.set_source(config["settings"].get("show_input", ""))   # (a microphone only if you chose one)
        self.games = Games(config, self._changed)
        self.obs = ObsWatcher(config, self._changed)
        self.mqtt = HomeAssistant(self, config, self._changed)   # (your lights in Home Assistant: mqtt.py)
        self.automations = Automations(self)
        self.away = Away(self)
        self.sleep = SleepTimer(self)
        self.wake = WakeUp(self)
        self.glide = PresetGlide(self)      # a schedule's slow change into a preset, and a wake-up's end (glide.py)
        self.cycle = PresetCycle(self)
        self.focus = FocusTimer(self)
        self.countdown = Countdown(self)    # kitchen timers that pulse the lights when they end (countdown.py)
        self.breathe = BreatheTimer(self)
        self.newyear = NewYearCountdown(self)   # the countdown to the new year and the fireworks (newyear.py)
        self.wallpaper = WallpaperFollow(self)
        self.night = NightLimit(self)
        self.idledim = IdleDim(self)        # the lights dim while nobody touches the keyboard or mouse (idledim.py)
        self.battery = BatteryEase(self)    # the PC's lights go easy while the laptop runs on battery (battery.py)
        self.oktowake = OkToWake(self)      # one lamp amber at bedtime, green at wake time (oktowake.py)
        self.quiet = QuietHours(self)       # what flashes the lights by itself stays dark at night (quiet.py)
        self.presence = Presence(self)
        self.reminders = Reminders(self)    # a soft pulse to look away, stand up or drink water (reminders.py)

    # ---- lifecycle -------------------------------------------------------------------

    def start(self) -> None:
        for dev_id, entry in list(self.config["devices"].items()):
            self._add_entry(dev_id, entry)
        self.openrgb.start()
        self.razer.start()
        self.steelseries.start()
        self.discovery.start()
        self.engine.start()
        for name in ("games", "obs", "mqtt", "automations", "night", "oktowake", "presence", "reminders", "idledim", "battery", "attention", "soundalerts", "newyear", "busy", "netwatch", "rainwatch", "airwatch"):
            try:                    # (one part failing to start mustn't keep the rest from starting)
                getattr(self, name).start()
            except Exception:
                log.exception("Couldn't start %s", name)
        threading.Thread(target=self._monitor, name="monitor", daemon=True).start()
        threading.Thread(target=self._scheduler, name="schedule", daemon=True).start()
        threading.Thread(target=self._discover_direct, name="direct-discovery", daemon=True).start()

    DIRECT_RETRIES = (30.0, 120.0, 600.0)     # seconds after the start: a keyboard or card that wasn't ready at first is looked for again

    def _discover_direct(self) -> None:
        """Lights OpenRGB can't drive that the app talks to itself: ASRock graphics cards over
        the card's I2C, and QMK keyboards with SignalRGB's protocol over USB. Looked for at the start,
        and again a few times in the first minutes (a device that wasn't ready then)."""
        self._discover_direct_once(retry=False)
        passed = 0.0
        for at in self.DIRECT_RETRIES:
            if self._stop.wait(at - passed):
                return
            passed = at
            try:
                self._discover_direct_once(retry=True)
            except Exception:
                log.exception("Looking again for graphics cards and keyboards failed")

    def _discover_direct_once(self, retry: bool) -> None:
        found = False
        for kind, discover in (("asrock_gpu", asrock_gpu.discover), ("qmk", qmk_keyboard.discover)):
            if retry and any(d.kind == kind for d in list(self.devices.values())):
                continue                # (found before: not opened a second time)
            for dev in discover():
                if kind == "asrock_gpu":
                    dev.controller.on_status = self._changed
                self._register(dev)
                self._came_online(dev)
                found = True
        if found or not retry:
            self._changed()

    def _save_bounded(self, seconds: float = 5.0) -> None:
        """Save the settings, but never wait longer than this for a slow disk (closing must not hang)."""
        done = threading.Event()

        def save() -> None:
            try:
                self.config.save_now()
            except Exception:
                log.exception("Closing: saving the settings failed")
            finally:
                done.set()
        threading.Thread(target=save, name="final-save", daemon=True).start()
        if not done.wait(seconds):
            log.warning("Closing: the settings are still being saved after %.0f seconds", seconds)

    def stop(self) -> None:
        self._stop.set()
        self._save_bounded()        # (first: whatever a part below does or fails at, what you set is on the disk)
        if self.lights_off_for_shutdown:
            # Windows is shutting down and the lights were switched off for it. Every part below gives its light "its own state
            # again" as it stops (the muted microphone, busy, no internet, rain, a pulse): sent now, that would light the PC's
            # lights again while the PC closes. What's being applied now still finishes; nothing new is sent.
            for worker in list(self.workers.values()):
                try:
                    getattr(worker, "stop", lambda: None)()
                except Exception:
                    log.exception("Closing: a light's worker didn't stop")
        parts = [self.locks.stop, self.micmute.stop, self.busy.stop, self.nanotouch.stop, self.netwatch.stop, self.rainwatch.stop,
                 self.airwatch.stop, self.volume.stop, self.timerkeys.stop, self.hotkeyglow.stop, self.gamekeys.stop,
                 self.attention.stop, self.soundalerts.stop, self.automations.stop, self.sleep.stop, self.wake.stop,
                 self.glide.stop, self.cycle.stop, self.focus.stop, self.countdown.stop, self.breathe.stop, self.newyear.stop,
                 self.wallpaper.stop, self.night.stop, self.idledim.stop, self.battery.stop, self.oktowake.stop,
                 self.presence.stop, self.reminders.stop, self.games.stop, self.obs.stop, self.mqtt.stop, self.engine.stop,
                 self.discovery.stop, self.openrgb.stop,
                 self.razer.stop,           # (ends the session: Synapse gets its own effects back)
                 self.steelseries.stop]     # (gives the devices back to GG)
        for stop in parts:      # (each in its own try: one that fails mustn't keep the ones after it, the hand-back to Razer and SteelSeries, from running)
            try:
                stop()
            except Exception:
                log.exception("Closing: %s didn't stop", getattr(stop, "__self__", stop).__class__.__name__)
        for hub in list(self.hubs.values()):
            try:
                hub.close()
            except Exception:
                log.exception("Closing: a hub didn't close")
        self._save_bounded()        # (again: a part that stopped may have changed a setting)

    def signal_changed(self) -> None:
        """A signal (busy, internet, rain, the microphone, the battery) changed its state: tell the listeners
        that only want to know that (Home Assistant). Light enough to call from a signal's own lock."""
        for fn in list(self.signal_listeners):
            try:
                fn()
            except Exception:
                log.exception("signal listener failed")

    def _changed(self) -> None:
        self.revision += 1
        self.engine.poke()      # (a flash that ended, a light you left alone: the engine sleeps while no light shows a look)
        self.locks.sync()
        self.micmute.sync()
        self.signalkeys.sync()
        self.busy.sync()
        self.nanotouch.sync()
        self.netwatch.sync()
        self.rainwatch.sync()
        self.airwatch.sync()
        self.volume.sync()
        self.timerkeys.sync()
        self.hotkeyglow.sync()
        self.gamekeys.sync()
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:
                log.exception("listener failed")

    # ---- device registry -------------------------------------------------------------

    def _dropped(self, dev: Device) -> None:
        """A light that was answering stopped (Device.online): counted for "Dropped 7 times today"."""
        if self.devices.get(dev.id) is dev:
            self.drops.record(dev.id)

    def _register(self, dev: Device) -> None:
        dev.on_drop = self._dropped
        with self.lock:
            self.devices[dev.id] = dev
            saved = self.config["states"].get(dev.id)
            self.states.setdefault(dev.id, LightState.from_dict(saved))
            worker = self.workers.get(dev.id)
            if worker is None:
                self.workers[dev.id] = DeviceWorker(dev, self.report_error, self.engine.poke, hold=self._shutting_down)
            else:       # (a light that comes back as a new object, a SteelSeries or Razer one: its worker drives the new one)
                worker.device = dev
            dev.name = self.config["names"].get(dev.id) or dev.name
            self._balance_device(dev)
            self.night.fit(dev)
            self.battery.fit(dev)           # (a light that comes while the laptop runs on battery: its ceiling is in cap_for, its pause here)
            dev.glide = dev.moment = self.glide_seconds()
            dev.use_white = self.use_white()
            dev.overlay = self.overlay

    def _shutting_down(self) -> bool:
        return self.lights_off_for_shutdown

    def overlay(self, dev: Device, level: int) -> dict[int, RGB] | None:
        """The pixels to light on top of a look: the game keys while you play (gamekeys.py), over them the locks
        (lockkeys.py), the volume while it changes (volume.py), a running timer on the F-keys (timerkeys.py), over them the
        muted microphone (micmute.py), and on top the hotkey keys while you hold their modifiers (hotkeyglow.py). Later wins
        on a key they share. The signals (busy, no internet, rain, a low battery: signalkeys.py) come in between: they win over
        all of those, but not over the lock keys and the mute key. None when there is nothing (nearly always)."""
        locks, mute = self.locks.overlay(dev, level), self.micmute.overlay(dev, level)
        parts = [p for p in (self.gamekeys.overlay(dev, level), locks, self.volume.overlay(dev, level),
                             self.timerkeys.overlay(dev, level), mute, self.hotkeyglow.overlay(dev, level)) if p]
        sig = self.signalkeys.overlay(dev, level)
        if sig:
            out = {k: v for p in parts for k, v in p.items()}
            for k, v in sig.items():
                if k not in (locks or ()) and k not in (mute or ()):
                    out[k] = v
            return out
        if len(parts) > 1:
            return {k: v for p in parts for k, v in p.items()}
        return parts[0] if parts else None

    def _add_entry(self, dev_id: str, entry: dict) -> Device | Hub | None:
        """Make the light (or hub) for a config entry and connect it in the background."""
        driver = drivers().get(entry.get("kind", ""))
        if driver is None:
            return None
        try:
            made = driver.create(dev_id, entry)
        except Exception:
            log.exception("Could not set up %s", dev_id)
            return None
        if isinstance(made, Hub):
            self.hubs[dev_id] = made
            made.on_lights = lambda lights, hub=made: self._hub_lights(hub, lights)
            self._connect_hub_async(made)
        else:
            self._register(made)
            self._connect_async(made)
        return made

    def _connect_hub_async(self, hub: Hub) -> None:
        with self.lock:
            if hub.id in self._connecting:
                return
            self._connecting.add(hub.id)
        threading.Thread(target=self._connect_hub, args=(hub,), name=f"connect:{hub.id}", daemon=True).start()

    def _connect_hub(self, hub: Hub) -> None:
        try:
            hub.connect()
        except NotPairedError as e:
            hub.online, hub.error = False, str(e)
        except Exception as e:
            hub.online, hub.error = False, friendly_error(e)
        else:
            hub.online, hub.error = True, None
            if self.hubs.get(hub.id) is not hub:
                hub.close()         # (forgotten, or a WLED switched back to one light, while it was connecting: its lights don't come back)
                return
            self._take_over(hub)
            for dev in list(hub.devices.values()):
                if dev.id not in self.devices:
                    self._register(dev)
                self._connect_async(dev)
        finally:
            with self.lock:
                self._connecting.discard(hub.id)
            self._changed()

    def _hub_lights(self, hub: Hub, lights: list[Device]) -> None:
        """Lights a hub gained after it connected (a WLED segment added in WLED's own app), or lost
        (told with an empty list: they are offline now)."""
        if self.hubs.get(hub.id) is hub:
            for dev in lights:
                with self.lock:
                    new = dev.id not in self.devices
                if new:
                    self._register(dev)
                self._connect_async(dev)
        self._changed()

    def connecting(self) -> bool:
        """Is any light still being connected? (A command at a cold start waits for this to end.)"""
        with self.lock:
            return bool(self._connecting)

    def _connect_async(self, dev: Device) -> None:
        with self.lock:
            if dev.id in self._connecting:
                return
            self._connecting.add(dev.id)
        threading.Thread(target=self._connect, args=(dev,), name=f"connect:{dev.id}", daemon=True).start()

    def _connect(self, dev: Device) -> None:
        try:
            dev.connect()
        except NotPairedError as e:
            dev.online, dev.error = False, str(e)
        except Exception as e:
            dev.online, dev.error = False, friendly_error(e)
        else:
            self._came_online(dev)
        finally:
            with self.lock:
                self._connecting.discard(dev.id)
            self._changed()

    def _came_online(self, dev: Device) -> None:
        dev.name = self.config["names"].get(dev.id) or getattr(dev, "reported_name", dev.name)
        with self.lock:
            if dev.id not in self.workers or dev.id not in self.states:
                return      # (forgotten while it was connecting: nothing to show it on, and it stays forgotten)
            has_saved = dev.id in self.config["states"]
            if (self.force_on and has_saved and dev.id not in self._forced and dev.id not in self.config["hidden"]
                    and dev.id not in self.locked_ids()):   # (a light you leave alone isn't switched on for you)
                # Started with Windows: switch the light on with its last look.
                self._forced.add(dev.id)
                self.states[dev.id] = self.states[dev.id].patched({"on": True})
                self.config["states"][dev.id] = self.states[dev.id].to_dict()
                self.config.save_soon()
            if dev.id in self._applied or (has_saved and self.config["settings"].get("restore_on_launch", True)):
                self._applied.add(dev.id)
                self.workers[dev.id].submit(self.states[dev.id])
                self.micmute.repaint(dev.id)     # (the light that shows the muted microphone is red again, not its own look)
                self.busy.repaint(dev.id)        # (and the light that shows you are busy is red again)
                self.netwatch.repaint(dev.id)    # (and the light that shows the internet is down is dim again)
                self.rainwatch.repaint(dev.id)   # (and the light that shows rain is on the way is blue again)
                self.airwatch.repaint(dev.id)    # (and the light that shows poor air is its color again)
                self.battery.repaint(dev.id)     # (and the light that shows the battery is low is amber again)
                self.attention.repaint(dev.id)   # (and the light that glows for a program glows again)
            elif not has_saved:
                current = dev.read_state()
                if current:
                    self.states[dev.id] = self.states[dev.id].patched(current)

    def _on_openrgb_change(self) -> None:
        for dev in list(self.openrgb.devices.values()):
            if dev.id not in self.devices:
                self._register(dev)
            if dev.online:
                self._came_online(dev)
        self._changed()

    def _on_razer_change(self) -> None:
        """The Razer lights offered changed (switch, ticked types) or one started or stopped answering."""
        offered = dict(self.razer.devices)
        with self.lock:
            for dev_id in [i for i, d in self.devices.items() if d.kind == "razer" and i not in offered]:
                self.devices.pop(dev_id, None)    # (its worker and saved look stay for the next time it is switched on)
                self._razer_up.discard(dev_id)
                self.drops.forget(dev_id)
            for dev in offered.values():
                if dev.id not in self.devices:
                    self._register(dev)
        for dev in offered.values():
            if not dev.online:
                self._razer_up.discard(dev.id)
            elif dev.id not in self._razer_up:
                self._razer_up.add(dev.id)
                self._came_online(dev)
        self._changed()

    def _on_steelseries_change(self) -> None:
        """SteelSeries lights come and go with the switch in Setup (their looks are kept for next time)."""
        present = dict(self.steelseries.devices)
        with self.lock:
            for dev_id in [i for i, d in self.devices.items() if d.kind == "steelseries" and i not in present]:
                self.devices.pop(dev_id).streaming = False
                self.drops.forget(dev_id)
        for dev in present.values():
            if dev.id not in self.devices:
                self._register(dev)
            if dev.online:
                self._came_online(dev)
        self._changed()

    def _on_discovered(self, found: Found) -> None:
        """A light or hub seen on the network (or added by hand): add it, or follow a new IP."""
        with self.lock:
            uuid = found.extra.get("uuid")      # (a hub that tells its own id, Home Assistant: it is still the same one on a new address)
            known = self.hubs.get(found.dev_id) or self.devices.get(found.dev_id) or next(
                (d for d in [*self.hubs.values(), *self.devices.values()]
                 if d.id in self.config["devices"] and d.kind == found.kind
                 and (getattr(d, "host", None) == found.host
                      or (uuid and self.config["devices"][d.id].get("uuid") == uuid))), None)
            if known is not None and uuid and known.id in self.config["devices"]:
                entry = self.config["devices"][known.id]
                if entry.get("uuid") != uuid:
                    entry["uuid"] = uuid
                    self.config.save_soon()
            if known is None:
                entry = found.entry()
                self.config["devices"][found.dev_id] = entry
                self.config.save_soon()
        if known is None:
            log.info("Found %s %s at %s", found.kind, found.label or found.dev_id, found.host)
            self._add_entry(found.dev_id, entry)
            self._changed()
            return
        if found.host and getattr(known, "host", found.host) != found.host:
            known.host = found.host
            self.config["devices"].get(known.id, {})["host"] = found.host
            self.config.save_soon()
        if not known.online:
            self._reconnect(known)

    def _reconnect(self, target: Device | Hub) -> None:
        if isinstance(target, Hub):
            self._connect_hub_async(target)
        else:
            self._connect_async(target)

    def retry_lights(self, ids: list[str] | None = None, wait: float = 6.0) -> None:
        """"Try again": the lights (and bridges) that don't answer are tried now instead of at the next look (_monitor_once),
        and this returns once they have answered or given up (at most `wait` seconds). `ids`: only these lights (and their
        bridge). The ones that reconnect by themselves (OpenRGB, Razer, SteelSeries, the graphics card) are left to it."""
        with self.lock:
            hubs = [h for h in self.hubs.values() if not h.online and h.paired
                    and (ids is None or any(i == h.id or i.startswith(h.id + ":") for i in ids))]
            devs = [d for d in self.devices.values() if (ids is None or d.id in ids) and not d.online
                    and (is_network(d) or d.kind == "qmk") and getattr(d, "paired", True)]
        for hub in hubs:
            self._connect_hub_async(hub)
        for dev in devs:
            self._connect_async(dev)
        asked = {x.id for x in [*hubs, *devs]}
        until = time.monotonic() + wait
        while time.monotonic() < until:
            with self.lock:
                if not asked & self._connecting:
                    return
            if self._stop.wait(0.05):
                return

    def _monitor(self) -> None:
        last_error, last_logged = "", float("-inf")
        while not self._stop.wait(15):
            try:
                self._monitor_once()
            except Exception as e:      # (one failed look mustn't end the thread: offline lights and hubs are retried from here)
                text = f"{type(e).__name__}: {e}"
                now = time.monotonic()
                if text != last_error or now - last_logged > 600:      # (the same error every 15 seconds: logged now and then)
                    log.exception("Looking for lights that dropped failed")
                    last_error, last_logged = text, now

    def _monitor_once(self) -> None:
        self.drops.look()       # (a long gap since the last look: the PC slept, so what dropped meanwhile isn't counted)
        for hub in list(self.hubs.values()):
            if not hub.online and hub.paired:
                self._connect_hub_async(hub)
            elif hub.online:
                try:
                    hub.poll()      # (a hub whose lights can change on the device looks now and then: WLED segments)
                except Exception:
                    log.exception("Looking at %s failed", hub.id)
        for dev in list(self.devices.values()):
            # Retried while offline: network lights, and a keyboard that was re-plugged.
            if (is_network(dev) or dev.kind == "qmk") and not dev.online and getattr(dev, "paired", True):
                self._connect_async(dev)

    def report_error(self, dev: Device, exc: Exception) -> None:
        if getattr(exc, "winerror", None) == 10055:  # WSAENOBUFS: send queue briefly full, drop the frame
            return
        log.warning("%s: %s", dev.name, str(exc) or type(exc).__name__)   # (some say nothing, like OpenRGBDisconnected)
        if dev.kind == "asrock_gpu":
            pass  # its controller retries on its own and reports its state
        elif dev.kind == "openrgb":
            if isinstance(exc, OSError):
                self.openrgb.mark_disconnected()
            else:
                dev.error = friendly_error(exc)
        elif isinstance(exc, OSError):
            dev.online, dev.streaming, dev.error = False, False, friendly_error(exc)
        else:
            dev.error = friendly_error(exc)
        self._changed()

    # ---- used by the effect engine ------------------------------------------------------

    def stream_targets(self) -> list[tuple[Device, LightState]]:
        out = []
        for dev_id, dev in list(self.devices.items()):
            st = self.states.get(dev_id)
            if dev_id in self._identifying or dev_id == self.micmute.painted or dev_id == self.busy.painted or dev_id == self.netwatch.painted or dev_id == self.rainwatch.painted or dev_id == self.airwatch.painted or dev_id == self.battery.painted or dev_id in self.attention.painted:
                continue   # (flashing, red for the muted microphone or for busy, dim for no internet, amber for a low battery, or pulsing for a program that wants you: the effect must not draw over it)
            if getattr(dev, "cap", None) == 0 or (getattr(dev, "plain_only", False) and st is not None and st.moves):
                continue   # (switched off, or moving looks paused, on battery: battery.py; painted keys hold still anyway)
            if st and dev.streaming and dev.online and st.on and (st.mode == "effect" or st.pulses_plain) and dev.pixel_count:
                out.append((dev, st))
        return out

    # ---- operations (UI / tray) --------------------------------------------------------------

    def visible_ids(self) -> list[str]:
        hidden = set(self.config["hidden"])
        return [i for i in self.devices if i not in hidden]

    # ---- "leave this light alone": lights that only change when you change them yourself --------
    #
    # One rule for all of it: a change reaches a locked light only when it is made by hand on that
    # light (by_hand=True: its own switch, slider or Color & effects, its row on the phone, a command
    # that names it). Everything else (all lights, a group, a preset, an automatic look, the light
    # show, schedules, timers, away, Undo) goes through _apply without by_hand and is cut down to the
    # lights that aren't locked right there, so no caller has to remember it. targets() is the same
    # cut for code that has to choose lights before it changes them (to count them, or to see whether
    # there are any).

    def locked_ids(self) -> set[str]:
        return {str(i) for i in self.config.data.get("locked") or []}

    def is_locked(self, dev_id: str) -> bool:
        return dev_id in self.locked_ids()

    def held_ids(self) -> set[str]:
        """The light OK to wake holds from bedtime to the end of the green (oktowake.py): left alone like a locked
        one, but only for the night. It has no lock of its own to take: this is asked with the manager's lock held."""
        return self.oktowake.held_ids()

    def cap_for(self, dev_id: str) -> int | None:
        """The ceiling for one light now: the lowest of the night limit's (night.py), the dim for being idle's (idledim.py) and
        the one for running on battery (battery.py)."""
        caps = [c for c in (self.night.cap_for(dev_id), self.idledim.cap_for(dev_id), self.battery.cap_for(dev_id)) if c is not None]
        return min(caps) if caps else None

    def left_alone_ids(self) -> set[str]:
        """Lights that nothing automatic changes: the ones you leave alone, and the one OK to wake holds."""
        return self.locked_ids() | self.held_ids()

    def targets(self, ids: list[str] | None = None, by_hand: bool = False) -> list[str]:
        """The lights a change reaches: `ids` (None: every visible light) without the locked ones,
        unless the change is made by hand on the lights it names."""
        with self.lock:
            pool = list(self.visible_ids() if ids is None else dict.fromkeys(ids))
            if by_hand:
                return pool
            locked = self.left_alone_ids()
            return [i for i in pool if i not in locked]

    def set_locked(self, dev_id: str, locked: bool) -> None:
        """Leave a light alone (or let Glowstage change it again). It keeps its look as it is."""
        with self.lock:
            dev = self.devices.get(dev_id)
            if dev is None:
                raise ValueError("That light isn't there any more")
            ids = [i for i in self.config.data.get("locked") or [] if i != dev_id]
            if locked:
                ids.append(dev_id)
            self.config.data["locked"] = ids
            # The night limit is a ceiling for the lights Glowstage drives: a light you leave alone
            # is yours (a reading lamp at full is what you set), so it gets no ceiling.
            dev.cap = self.cap_for(dev_id)
            dev.plain_only = self.battery.plain_for(dev_id)
            st = self.states.get(dev_id)
            again = self.workers.get(dev_id) if st is not None and st.on and dev.online else None
            if again is not None:
                st = self.micmute.effective(dev_id, st)    # (the red of the mute or the glow stays, under the new ceiling)
        if again is not None:
            again.submit(st)            # (so the light takes or loses the ceiling now)
        self.config.save_soon()
        self._changed()

    def update(self, ids: list[str] | None, patch: dict, by_hand: bool = False) -> None:
        """Change lights: no preset is showing any more. by_hand: the window or the phone names
        these lights themselves (not "all lights" or a group), so locked ones change too."""
        targets = self.targets(ids, by_hand)
        if patch.get("effect") == paintkeys.EFFECT and patch.get("mode", "effect") == "effect":
            targets = [i for i in targets if paintkeys.has_keys(self.devices[i])]    # (My keyboard: only for lights that have keys)
            if not targets:
                return
        if not targets and self.left_alone_ids():
            return              # (everything it named is left alone: nothing changed, so the preset keeps showing)
        # (switching lights off and on again doesn't change the look: the preset stays)
        keep = set(patch) <= {"on"}
        self._apply({dev_id: patch for dev_id in targets},
                    preset=self.config["settings"].get("active_preset", "") if keep else "", by_hand=by_hand)
        if targets:
            self.note_look_used(patch)

    def _apply(self, patches: dict[str, dict], preset: str, save: bool = True, by_hand: bool = False) -> None:
        """Patch many lights at once: one save and one change for all of them. (save=False:
        for now only, the lights come back with their saved state next time. by_hand: see above;
        locked lights are left out otherwise, and when that leaves nothing the preset stays.)"""
        if not by_hand:
            locked = self.left_alone_ids()
            if locked:
                kept = {i: p for i, p in patches.items() if i not in locked}
                if patches and not kept:
                    return
                patches = kept
        with self.lock:
            changed = {}
            for dev_id, patch in patches.items():
                if dev_id not in self.devices or not patch:
                    continue
                st = self.states[dev_id].patched(patch)
                if st != self.states[dev_id]:
                    changed[dev_id] = patch      # (a light that already looks like this isn't a change)
                self.states[dev_id] = st
                if save:
                    self.config["states"][dev_id] = st.to_dict()
                self._applied.add(dev_id)
                self._touches[dev_id] = self._touches.get(dev_id, 0) + 1
                self.idledim.touched(dev_id)    # (a light dimmed for being idle is its own again: this is its look now)
                self.workers[dev_id].submit(st)
            self.config["settings"]["active_preset"] = preset
            if changed:
                self._log_change(self._change_words(changed))
        if save:
            self.config.save_soon()
        self._changed()

    # ---- why did my lights change? the last 30 changes and what did them -----------------------
    #
    # A change to how the lights look is logged at the one place all of them pass (_apply). The frames
    # of an effect don't come through there (they go straight to the light), so they never show up here.
    # The cause comes from the caller, like origin(): a context manager around it. A change nobody gave
    # a cause (the window's api gives one for every call) is "Glowstage itself".
    #
    # Short-lived things that paint a light without changing what is saved (a program's pulse, a
    # countdown ringing, a break reminder, the internet-down light, the muted microphone) are told with
    # note(): one entry per event, marked with a "kind" ("pulse" or "signal"). They are only for reading:
    # not a step of Undo or Redo (those are kept apart, see remember()), nothing of them is saved, and
    # Undo never goes to or past one.

    @contextlib.contextmanager
    def cause(self, text: str, ramp: bool = False):
        """Changes made inside this block are logged as done by `text` ("Phone", "Schedule 23:00").
        ramp: a slow fade or sunrise that changes the lights step by step: all its steps are one
        entry, however far apart they are."""
        before = (getattr(self._cause, "text", ""), getattr(self._cause, "ramp", False))
        self._cause.text, self._cause.ramp = text, ramp
        self._cause.depth = getattr(self._cause, "depth", 0) + 1
        try:
            yield
        finally:
            self._cause.text, self._cause.ramp = before
            self._cause.depth -= 1
            if not self._cause.depth:       # (what was remembered in here and not logged in here never will be)
                self._cause.step = 0

    @contextlib.contextmanager
    def saying(self, text: str):
        """The change made inside this block has these words in the log ("Preset Cozy"). The
        outermost caller's words win: an Undo that puts the lights back is "Undo", not "Lights put back"."""
        before = getattr(self._said, "text", "")
        if not before:
            self._said.text = text
        try:
            yield
        finally:
            self._said.text = before

    def _change_words(self, patches: dict[str, dict]) -> str:
        """What a change was in a few words: the caller's own, or told from the patches."""
        said = getattr(self._said, "text", "")
        if said:
            return said
        ids = list(patches)
        first = patches[ids[0]]
        same = all(p == first for p in patches.values())
        patch = first if same else {k: first[k] for k in first if all(k in p for p in patches.values())}
        words = self.describe_change(ids, patch)
        if set(patch) == {"brightness"} or (not same and set().union(*patches.values()) == {"brightness"}):
            tail = words[len("A change on "):] if words.startswith("A change on ") else "all lights"
            what = f"Brightness {patch['brightness']}%" if same else "Brightness"
            return what + ("" if tail == "all lights" else f" on {tail}")
        return words

    def _log_change(self, what: str, by: str = "") -> None:
        """One more change in the log; the same change again by the same cause within a couple of
        seconds (a slider being dragged) updates the newest entry instead of adding thirty.
        The first entry after remember(), on the same thread, is that step's: it carries its id, so the
        list can offer the way back. (Not a change told with its own `by`: note_change.)"""
        step = 0
        if not by:
            step, self._cause.step = getattr(self._cause, "step", 0), 0
        by = by or getattr(self._cause, "text", "") or "Glowstage itself"
        ramp = getattr(self._cause, "ramp", False)
        now = time.time()
        shape = re.sub(r"\d+", "", what)
        with self.lock:
            last = self._changes[-1] if self._changes else None
            if (last and not last.get("kind") and last["by"] == by and re.sub(r"\d+", "", last["what"]) == shape
                    and (now - last["at"] < CHANGE_MERGE or (ramp and last.get("ramp")))):
                last["what"], last["at"] = what, now
                if step:
                    last["step"] = step         # (a drag keeps its step; a newer one takes over, and the earlier has its own row in the list)
            else:
                self._changes.append({"at": now, "what": what, "by": by, **({"ramp": True} if ramp else {}),
                                      **({"step": step} if step else {})})
                del self._changes[:-CHANGE_LOG]

    def note_change(self, what: str, by: str) -> None:
        """A change to the lights that doesn't go through _apply (the night limit's ceiling coming
        or going), for the log."""
        self._log_change(what, by)

    def note(self, what: str, by: str, ids=(), kind: str = "pulse") -> None:
        """A pulse or a signal that painted lights without changing them, for the list ("Discord wants your
        attention", "Internet is down: showing it on Desk strip"). kind: "pulse" (a short flash of light) or
        "signal" (a light that shows a state, like no internet or a muted microphone: tell its start and its
        end, not every repaint). Not a change you can undo: no Undo step, nothing saved, and Undo never goes
        to or past it. Safe from any thread. The same words by the same cause again within a minute are one
        entry (its time moves on), and the list keeps only the last PULSE_KEEP of these, so they can't push
        the real changes out."""
        kind = kind if kind in ("pulse", "signal") else "pulse"
        if kind == "signal":
            self.battery.nudge()        # (a light that shows a signal keeps its brightness on battery: battery.py looks again; takes no lock)
        now = time.time()
        with self.lock:
            names = [self.devices[i].name for i in dict.fromkeys(ids or ()) if i in self.devices]
            for old in reversed(self._changes):
                if now - old["at"] >= PULSE_MERGE:
                    break
                if old.get("kind") == kind and old["what"] == what and old["by"] == by:
                    self._changes.remove(old)       # (it comes again as the newest)
                    break
            self._changes.append({"at": now, "what": what, "by": by, "kind": kind, "lights": names})
            for old in [c for c in self._changes if c.get("kind")][:-PULSE_KEEP]:
                self._changes.remove(old)
            del self._changes[:-CHANGE_LOG]

    @staticmethod
    def _shown(c: dict, live=()) -> dict:
        """An entry as the window and the phone get it; a pulse or signal also says its kind and which lights.
        live: the ids of the steps Undo can still use; an entry of one of them says which ("step")."""
        out = {k: c[k] for k in ("at", "what", "by")}
        if c.get("step") in live:
            out["step"] = c["step"]
        if c.get("kind"):
            out["kind"], out["lights"] = c["kind"], list(c.get("lights") or [])
        return out

    def change_log(self) -> list[dict]:
        """The last changes to the lights, newest first: when, what, and what did it. Pulses and signals are in
        it too, with "kind" ("pulse" or "signal") and "lights" (their names): they have no Undo. A change
        you can still go back before has "step": its id for undo_to (see undo_history)."""
        live = {s.id for s in self._live_steps()}
        with self.lock:
            return [self._shown(c, live) for c in reversed(self._changes)]

    def last_change(self) -> dict | None:
        """What Home and the phone show as the last change (None: nothing since Glowstage started): the newest
        real change, unless a pulse or signal is newer and under a minute old. Someone who just saw the lights
        pulse is asking about that; a minute later it would hide the change that really is how their lights
        are set. (With no real change at all, the newest pulse shows.) The whole list is change_log()."""
        with self.lock:
            if not self._changes:
                return None
            newest = self._changes[-1]
            real = next((c for c in reversed(self._changes) if not c.get("kind")), None)
            fresh = time.time() - newest["at"] < PULSE_FRESH
            return self._shown(newest if real is None or (newest is not real and fresh) else real)

    # ---- undo: back through the last big changes by hand, one step at a time ----------------

    @property
    def _undo(self) -> Step | None:
        """The newest step (looks first), or None. Setting None forgets the whole history."""
        return self._steps[-1] if self._steps else None

    @_undo.setter
    def _undo(self, value) -> None:
        with self.lock:
            self._steps = []
            self._redo = []
            if value is not None:
                self._step_seq += 1
                self._steps.append(Step(value[0], value[1], "A change", time.time(), self._step_seq))

    @contextlib.contextmanager
    def origin(self, text: str):
        """Steps remembered inside this block start with `text` ("From your phone: Preset Cozy")."""
        before = getattr(self._origin, "text", "")
        self._origin.text = text
        try:
            yield
        finally:
            self._origin.text = before

    def describe_change(self, ids: list[str] | None, patch: dict, group: str = "") -> str:
        """A change to lights in a few words, for the history: "Color on Desk", "All off",
        "Look Fire on all lights". ids None (or every light there is) is all lights; group: the
        name of the group these lights are."""
        with self.lock:
            free = self.targets()
            if group:
                who, everyone = group, False
            elif not ids or (len(ids) > 1 and set(free) <= set(ids)):
                who, everyone = "all lights", True
            elif len(ids) == 1:
                who, everyone = (self.devices[ids[0]].name if ids[0] in self.devices else "a light"), False
            else:
                who, everyone = f"{len(ids)} lights", False
        if patch.get("mode") == "effect" or "effect" in patch:
            fx = patch.get("effect")
            return f"Look {EFFECTS[fx].name if fx in EFFECTS else fx or 'effect'} on {who}"
        if "mode" in patch or "color" in patch:
            return f"Color on {who}"
        if "on" in patch:
            state = "on" if patch["on"] else "off"
            return f"All {state}" if everyone else f"{who} {state}"
        return f"A change on {who}"

    def remember(self, what: str = "") -> None:
        """Before a big change by hand (a preset, everything on or off, an effect): how the
        lights look now, with `what` the change is in a few words, as a step for undo(). The last
        ten steps are kept, in memory only. Automatic looks and schedules don't: they put back
        their own. A step before which the lights looked the same as now changed nothing: it goes
        (the new step takes its words when it has none of its own). The same change again within a
        couple of seconds (a color or a slider being dragged) is still the newest step: Undo goes back to
        before the drag, and one drag doesn't push the other steps out. A new change ends Redo."""
        with self.lock:
            looks, preset = self.looks(), self.config["settings"].get("active_preset", "")
            gone = None
            while self._steps and (self._steps[-1].looks, self._steps[-1].preset) == (looks, preset):
                gone = self._steps.pop()
            if what or not gone:
                origin = getattr(self._origin, "text", "")
                words = (f"{origin}: " if origin else "") + (what or "A change")
            else:
                words = gone.what
            words, now = words[:80], time.time()
            last = self._steps[-1] if self._steps else None
            shape = lambda text: re.sub(r"\bBrightness \d+%", "Brightness", text)
            if last and what and shape(last.what) == shape(words) and 0 <= now - last.at < CHANGE_MERGE:
                self._steps[-1] = last._replace(what=words, at=now)
            else:
                self._step_seq += 1
                self._steps.append(Step(looks, preset, words, now, self._step_seq))
                del self._steps[:-UNDO_STEPS]
            self._redo.clear()
            # (the change that follows on this thread is this step's in the log; outside a cause() nothing bounds
            # that, so nothing is linked: better no button than one on somebody else's change)
            self._cause.step = self._steps[-1].id if getattr(self._cause, "depth", 0) else 0

    @contextlib.contextmanager
    def remembered(self, what: str):
        """remember(what) for a change that may still be refused (a timer that finds no light on): a refused
        one leaves Undo and Redo as they were, instead of a step that changed nothing and an emptied Redo."""
        with self.lock:
            steps, redo = list(self._steps), list(self._redo)
        self.remember(what)
        try:
            yield
        except BaseException:
            with self.lock:
                self._steps, self._redo = steps, redo
            self._cause.step = 0
            raise

    def _live_steps(self) -> list[Step]:
        """The steps Undo can still use: not the newest ones before which the lights look just
        as they do now (a change that was refused, or made by hand again)."""
        with self.lock:
            now = (self.looks(), self.config["settings"].get("active_preset", ""))
            steps = list(self._steps)
        while steps and (steps[-1].looks, steps[-1].preset) == now:
            steps.pop()
        return steps

    def can_undo(self) -> bool:
        return bool(self._live_steps())

    def can_redo(self) -> bool:
        with self.lock:
            return bool(self._redo)

    def undo_history(self) -> dict:
        """What the window shows: "steps" (newest first: what the change was, when, and an id for
        undo_to) and "redo" (what Redo would bring back, the next one first)."""
        steps = self._live_steps()
        with self.lock:
            redo = [step for _, _, step in reversed(self._redo)]
        shown = lambda s: {"id": s.id, "what": s.what, "at": s.at}
        return {"steps": [shown(s) for s in reversed(steps)], "redo": [shown(s) for s in redo]}

    def undo(self) -> bool:
        """The lights as they were before the newest step; again goes one step further back."""
        return self.undo_to(None)

    def undo_to(self, step_id: int | None) -> bool:
        """The lights as they were just before step `step_id` (None: the newest step), which
        takes back every step after it too. Redo can bring them back, one at a time."""
        steps = self._live_steps()
        with self.lock:
            if step_id is None:
                at = len(steps) - 1
            else:
                at = next((k for k, s in enumerate(steps) if s.id == step_id), -1)
            if at < 0:
                return False
            undone = steps[at:]
            now = (self.looks(), self.config["settings"].get("active_preset", ""))
            # (each step can be redone to the lights as they were when the next one began)
            after = [(n.looks, n.preset) for n in undone[1:]] + [now]
            self._redo.extend((*a, s) for a, s in reversed(list(zip(after, undone))))
            del self._redo[:-UNDO_STEPS]
            self._steps = steps[:at]
        self.glide.cancel()             # (a slow change under way is over: a light it had not moved yet must not go on)
        self._cause.step = 0            # (the entry that says "Undo" is no step)
        with self.saying("Undo"):
            self.restore_looks(undone[0].looks, undone[0].preset)
        return True

    def redo(self) -> bool:
        """One step forward again, after Undo (until a new change is made)."""
        with self.lock:
            if not self._redo:
                return False
            looks, preset, step = self._redo.pop()
            now = (self.looks(), self.config["settings"].get("active_preset", ""))
            self._steps.append(step._replace(looks=now[0], preset=now[1]))
            del self._steps[:-UNDO_STEPS]
        self.glide.cancel()
        self._cause.step = 0
        with self.saying("Redo"):
            self.restore_looks(looks, preset)
        return True

    def nudge_brightness(self, delta: int) -> None:
        """Every light that's on a bit brighter or darker (a hotkey), each from where it is."""
        with self.lock:
            patches = {i: {"brightness": max(1, min(100, self.states[i].brightness + delta))}
                       for i in self.targets() if i in self.states and self.states[i].on}
        if patches:
            self._apply(patches, preset="")

    def set_brightness_on(self, value: int) -> None:
        """Every light that's on gets this brightness (the tray); lights that are off stay as they are."""
        value = max(1, min(100, int(value)))
        with self.lock:
            patches = {i: {"brightness": value}
                       for i in self.targets() if i in self.states and self.states[i].on}
        if patches:
            self._apply(patches, preset="")

    def brightness_on(self) -> tuple[int, ...]:
        """The different brightness values of the lights that are on, sorted (for the tray's check)."""
        with self.lock:
            return tuple(sorted({self.states[i].brightness
                                 for i in self.targets() if i in self.states and self.states[i].on}))

    def groups_present(self) -> tuple[str, ...]:
        """Which of "pc" and "room" have visible lights (the PC's lights, and everything else)."""
        with self.lock:
            found = {"pc" if self.devices[i].group == "pc" else "room" for i in self.visible_ids()}
        return tuple(g for g in ("pc", "room") if g in found)

    def set_power_group(self, group: str, on: bool) -> None:
        """Switch the PC's lights ("pc") or the room's lights (all the others) on or off."""
        with self.lock:
            ids = [i for i in self.targets() if (self.devices[i].group == "pc") == (group == "pc")]
        if ids:
            self.update(ids, {"on": on})

    def group_any_on(self, group: str) -> bool:
        """Is any light of the PC ("pc") or of the room (the others) on? (What a hotkey flips.)"""
        with self.lock:
            return any(self.states[i].on for i in self.targets()
                       if self.devices[i].online and (self.devices[i].group == "pc") == (group == "pc"))

    # ---- your own groups of lights ("Desk", "Bed"): a list in the settings, next to the PC and room ----

    def my_groups(self) -> list[dict]:
        """Your groups as [{"name", "ids"}], in their order. The settings file can be edited by
        hand, so anything that isn't a group with a name (or repeats one) is skipped here."""
        out, seen = [], set()
        for g in self.config.data.get("groups") or []:
            name = g.get("name") if isinstance(g, dict) else None
            ids = g.get("ids") if isinstance(g, dict) else None
            if not isinstance(name, str) or not name.strip() or name.strip().casefold() in seen or not isinstance(ids, list):
                continue
            seen.add(name.strip().casefold())
            out.append({"name": name.strip(), "ids": [i for i in dict.fromkeys(ids) if isinstance(i, str)]})
        return out[:MAX_GROUPS]

    def find_group(self, name) -> str | None:
        """The real name of the group called `name`, in any case (names are unique that way); None if none."""
        key = name.strip().casefold() if isinstance(name, str) else ""
        return next((g["name"] for g in self.my_groups() if g["name"].casefold() == key), None)

    def group_lights(self, name: str) -> list[str]:
        """The lights of a group that exist right now and aren't hidden. (Ones that went away stay
        in the group, so they are back in it when they come back.)"""
        found = self.find_group(name)
        if found is None:
            raise ValueError("There's no such group")
        with self.lock:
            mine = next(g for g in self.my_groups() if g["name"] == found)["ids"]
            return [i for i in self.visible_ids() if i in mine]

    def _group_name(self, name, skip: str | None = None) -> str:
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            raise ValueError("Give the group a name")
        if len(name) > GROUP_NAME:
            raise ValueError(f"A group name can be {GROUP_NAME} letters at most")
        if any(g["name"].casefold() == name.casefold() and g["name"] != skip for g in self.my_groups()):
            raise ValueError(f"There's already a group called {name}")
        return name

    def _ticked(self, ids) -> list[str]:
        """The lights chosen for a group, checked: at least one, and all of them lights Glowstage has now."""
        if not isinstance(ids, (list, tuple)):
            raise ValueError("Choose at least one light")
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise ValueError("Choose at least one light")
        with self.lock:
            visible = self.visible_ids()
        if any(i not in visible for i in ids):
            raise ValueError("One of those lights is gone")
        return [i for i in visible if i in ids]

    def _save_groups(self, groups: list[dict]) -> None:
        self.config.data["groups"] = groups
        self.config.save_soon()
        self._changed()

    def create_group(self, name: str, ids) -> str:
        """A new group with these lights, last in the list. The name it got (trimmed)."""
        groups = self.my_groups()
        if len(groups) >= MAX_GROUPS:
            raise ValueError(f"You can have {MAX_GROUPS} groups at most")
        name = self._group_name(name)
        self._save_groups([*groups, {"name": name, "ids": self._ticked(ids)}])
        return name

    def rename_group(self, old: str, new: str) -> None:
        found = self.find_group(old)
        if found is None:
            raise ValueError("There's no such group")
        new = self._group_name(new, skip=found)
        self._rename_in_settings(found, new)
        self._save_groups([{**g, "name": new} if g["name"] == found else g for g in self.my_groups()])

    def _rename_in_settings(self, old: str, new: str) -> None:
        """The settings that name a group (the pulse's lights, the sound alerts, Someone's home, the
        breathing exercise) follow its rename: a name that no longer matches means "all lights" there."""
        s = self.config["settings"]
        same = lambda name: isinstance(name, str) and name.strip().casefold() == old.casefold()
        with self.lock:
            pulse = str(s.get("attention_lights") or "")
            if pulse.startswith("group:") and same(pulse[6:]):
                s["attention_lights"] = "group:" + new
            alerts = s.get("sound_alerts")
            if isinstance(alerts, dict) and str(alerts.get("lights", "")).startswith("group:") and same(alerts["lights"][6:]):
                s["sound_alerts"] = {**alerts, "lights": "group:" + new}
            alerts = s.get("sound_alerts")
            kinds = alerts.get("kinds") if isinstance(alerts, dict) else None
            if isinstance(kinds, dict):             # (a sound with lights of its own follows the rename too)
                moved = {key: {**one, "lights": "group:" + new} for key, one in kinds.items()
                         if isinstance(one, dict) and str(one.get("lights", "")).startswith("group:") and same(one["lights"][6:])}
                if moved:
                    s["sound_alerts"] = {**alerts, "kinds": {**kinds, **moved}}
            clapping = s.get("clap")
            if isinstance(clapping, dict) and str(clapping.get("lights", "")).startswith("group:") and same(clapping["lights"][6:]):
                s["clap"] = {**clapping, "lights": "group:" + new}
            here = s.get("presence")
            if isinstance(here, dict) and isinstance(here.get("groups"), list):
                s["presence"] = {**here, "groups": [new if same(g) else g for g in here["groups"]]}
            for sched in self.config.data.get("schedules") or []:      # (an on or off entry for the group)
                if isinstance(sched, dict) and isinstance(sched.get("lights"), str) \
                        and sched["lights"].startswith("group:") and same(sched["lights"][6:]):
                    sched["lights"] = "group:" + new
            last = s.get("breathe_last")
            if isinstance(last, dict) and same(last.get("group")):
                s["breathe_last"] = {**last, "group": new}
        if same(self.breathe.group):
            self.breathe.group = new

    def delete_group(self, name: str) -> None:
        """Removes the group only: its lights stay exactly as they are."""
        found = self.find_group(name)
        if found is None:
            raise ValueError("There's no such group")
        self._save_groups([g for g in self.my_groups() if g["name"] != found])

    def set_group_lights(self, name: str, ids) -> None:
        """The lights of a group, as chosen in its window. Lights that are gone (or hidden) right
        now are kept in it: the window can't show them, and they should be back when they are."""
        found = self.find_group(name)
        if found is None:
            raise ValueError("There's no such group")
        ticked = self._ticked(ids)
        with self.lock:
            visible = set(self.visible_ids())
        groups = self.my_groups()
        for g in groups:
            if g["name"] == found:
                g["ids"] = ticked + [i for i in g["ids"] if i not in visible]
        self._save_groups(groups)

    def move_group(self, name: str, step: int) -> None:
        """A group earlier (-1) or later (+1): Home, the phone and the tray show them in this order."""
        found = self.find_group(name)
        if found is None:
            raise ValueError("There's no such group")
        groups = self.my_groups()
        at = next(k for k, g in enumerate(groups) if g["name"] == found)
        groups.insert(max(0, min(len(groups) - 1, at + int(step))), groups.pop(at))
        self._save_groups(groups)

    def groups_info(self) -> list[dict]:
        """For the window: each group with all its lights (ids), how many of them exist now
        ("lights") and how many of those are on and answering ("on")."""
        with self.lock:
            visible = set(self.visible_ids())
            locked = self.locked_ids()
            out = []
            for g in self.my_groups():
                here = [i for i in g["ids"] if i in visible and i in self.states]
                # ("on" counts every light, locked or not: it says how it is. "locked" says how many a switch leaves alone.)
                out.append({"name": g["name"], "ids": g["ids"], "lights": len(here),
                            "on": sum(1 for i in here if self.states[i].on and self.devices[i].online),
                            "locked": sum(1 for i in here if i in locked)})
            return out

    def custom_any_on(self, name: str) -> bool:
        """Is any light of this group on (and answering)? What a toggle flips. (Not the ones you
        leave alone: a lamp that stays on must not keep the switch from turning the rest on.)"""
        with self.lock:
            return any(self.states[i].on and self.devices[i].online
                       for i in self.targets(self.group_lights(name)) if i in self.states)

    def _group_targets(self, name: str) -> tuple[list[str], int]:
        """The group's lights a switch reaches, and how many it leaves alone (locked)."""
        ids = self.group_lights(name)
        if not ids:
            raise ValueError("That group has no lights right now")
        free = self.targets(ids)
        if not free:
            raise ValueError("Every light in that group is left alone")
        return free, len(ids) - len(free)

    def set_group_power(self, name: str, on: bool) -> int:
        """A group's lights on or off, as one change that Undo takes back. How many of its lights
        it left alone (locked), for the window to say."""
        ids, left = self._group_targets(name)
        self.remember(f"{name} {'on' if on else 'off'}")
        self.update(ids, {"on": bool(on)})
        return left

    def set_group_brightness(self, name: str, value: int, undo: bool = True) -> int:
        """Every light of the group that is on gets this brightness (lights that are off stay as
        they are). A slider passes undo=False: not every step of a drag is a change to undo."""
        ids, left = self._group_targets(name)
        value = max(1, min(100, int(value)))
        with self.lock:
            ids = [i for i in ids if i in self.states and self.states[i].on]
        if ids:
            if undo:
                self.remember(f"Brightness {value}% on {name}")
            self.update(ids, {"brightness": value})
        return left

    def set_group_look(self, name: str, patch: dict) -> int:
        """A color or an effect (a patch like {"mode": "color", "color": "#ff8800"}) for the
        group's lights, as one change that Undo takes back."""
        ids, left = self._group_targets(name)
        self.remember(self.describe_change(ids, patch, name))
        self.update(ids, dict(patch))
        return left

    # ---- "Use this look on...": one light's look on other lights, as one change -----------------

    LOOK_KEYS = ("mode", "color", "color2", "effect", "speed", "my_colors", "pulse", "native", "palette", "follow")

    def _look_for(self, src: Device, st: LightState, dev: Device) -> tuple[dict, str]:
        """The look of `src` (its state `st`) as `dev` can show it: the patch, and "" when it is the
        look itself or a few words when it is the nearest thing (a plain color, the light's own)."""
        patch = {k: getattr(st, k) for k in self.LOOK_KEYS if k != "follow" or follow.chosen(st)}     # (the light it follows, only for a light that is following one)
        plain ={"mode": "color", "pulse": 0}
        if st.mode == "native":
            # (a light's own effect: its id means something only on the same kind of light that has it)
            have = {str(e.get("id")) for e in dev.native_effects()} if dev.kind == src.kind else set()
            if str(st.native) in have:
                return patch, ""
            return {**plain, "color": st.color}, "its built-in effect only runs on the same kind of light"
        if st.mode == "effect" and st.effect == paintkeys.EFFECT:
            if paintkeys.has_keys(dev) and dev.kind == src.kind and dev.pixel_count == src.pixel_count:
                return {**patch, "paint": dict(st.paint), "paint_base": st.paint_base}, ""
            why = "it has no keys to paint" if not paintkeys.has_keys(dev) else "its keys sit differently"
            return {**plain, "color": st.paint_base}, why
        if st.mode == "effect" and (st.effect not in EFFECTS or EFFECTS[st.effect].group == "timer"):
            return {**plain, "color": st.color}, "it can't show that effect"
        if follow.chosen(st) and follow.closes_cycle(self.states, dev.id, st.follow):
            # (a light that shows what another light shows: on that other light it would follow itself, round and round)
            return {**plain, "color": st.color}, "it would end up following itself"
        return patch, ""

    def check_follow(self, ids: list[str] | None, patch: dict, by_hand: bool = False) -> None:
        """Before a change that makes lights show what another light shows ("Same as another light"): a plain
        ValueError when a light has none to follow, the light is gone, or it would follow itself or a light that
        follows it (the other light follows it straight or through others: a circle, which has nothing to show).
        The lights that change together are looked at together, as they will be."""
        if patch.get("effect") != follow.EFFECT and "follow" not in patch:
            return
        with self.lock:
            after = {i: self.states[i].patched(patch) for i in self.targets(ids, by_hand) if i in self.states}
            states = {**self.states, **after}
            for i, st in after.items():
                src = follow.chosen(st)
                if not src:
                    if st.mode == "effect" and st.effect == follow.EFFECT:
                        raise ValueError("Choose a light to follow")
                    continue
                if src not in self.devices:
                    raise ValueError("That light isn't there any more")
                if src == i:
                    raise ValueError("A light can't follow itself")
                if follow.closes_cycle(states, i, src):
                    raise ValueError(f"{self.devices[src].name} already follows {self.devices[i].name}, straight or through other "
                                     "lights. Choose another light, so they don't follow each other in a circle.")

    def use_look_on(self, src_id: str, where: dict, with_brightness: bool = False) -> dict:
        """Put one light's look (its color or effect with speed, colors and pulse; its brightness only
        when asked) on other lights, as one change that Undo takes back. `where`: {"kind": "all" | "pc" |
        "room"}, {"kind": "group", "name"} or {"kind": "lights", "ids"}. A look a light can't show
        becomes the nearest thing it can ("near"); offline lights, and locked ones unless you named
        them, are left out ("left"). Returns {"count", "words", "left", "near"}."""
        kind = where.get("kind")
        named = kind == "lights"
        with self.lock:
            src = self.devices.get(src_id)
            if src is None:
                raise ValueError("That light isn't there any more")
            if kind == "all":
                pool = self.visible_ids()
            elif kind in ("pc", "room"):
                pool = [i for i in self.visible_ids() if (self.devices[i].group == "pc") == (kind == "pc")]
            elif kind == "group":
                pool = self.group_lights(where.get("name"))
            elif named:
                pool = self._ticked(where.get("ids"))
            else:
                raise ValueError("Choose where to put the look")
            st = self.states[src_id]
            pool = [i for i in pool if i != src_id]
            if not pool:
                raise ValueError("There are no other lights there")
            locked = self.locked_ids()
            patches, left, near = {}, [], []
            for i in pool:
                dev = self.devices[i]
                if not dev.online:
                    left.append({"name": dev.name, "why": "offline"})
                elif i in locked and not named:
                    left.append({"name": dev.name, "why": "left alone"})
                else:
                    patch, why = self._look_for(src, st, dev)
                    if with_brightness:
                        patch["brightness"] = st.brightness
                    patches[i] = patch
                    if why:
                        near.append({"name": dev.name, "why": why})
            if st.mode == "native":
                names = {str(e.get("id")): e.get("name") for e in src.native_effects()}
                what = f"Look {names.get(str(st.native)) or 'built-in effect'}"
            elif st.mode == "effect":
                what = f"Look {EFFECTS[st.effect].name if st.effect in EFFECTS else 'effect'}"
            else:
                what = "Color"
            if kind == "group":
                who = self.find_group(where.get("name"))
            elif kind in ("all", "pc", "room"):
                who = {"all": "all lights", "pc": "PC lights", "room": "room lights"}[kind]
            else:
                who = self.devices[next(iter(patches))].name if len(patches) == 1 else f"{len(patches)} lights"
        if not patches:
            raise ValueError("None of those lights can take it: " + ", ".join(f"{x['name']} is {x['why']}" for x in left[:3]))
        words = f"{what} from {src.name} on {who}"
        self.remember(words)
        with self.saying(words):
            self._apply(patches, preset="", by_hand=named)
        return {"count": len(patches), "words": words, "left": left, "near": near}

    def set_power_all(self, on: bool) -> None:
        self.update(None, {"on": on})
    def quick_look(self, patch: dict) -> None:
        """A color or a look from the tray: on the lights that are on, as one change; with every
        light off, on all of them (switched on): a click on "Warm white" should give light."""
        with self.lock:
            lit = [i for i in self.visible_ids() if i in self.states and self.states[i].on and self.devices[i].online]
        self.update(lit or None, {**patch, "on": True})

    def any_on(self) -> bool:
        """Is any light on that "all lights" would switch off? (Not the ones you leave alone.)"""
        with self.lock:
            return any(self.states[i].on for i in self.targets() if self.devices[i].online)

    # ---- the light show, from the tray, hotkeys and schedules ------------------------------

    def show_lights(self) -> list[str]:
        """The lights that join the show: visible and online, not taken out of it. A light you
        leave alone sits it out like one taken out."""
        out = set(self.config.data.get("show_excluded") or [])
        with self.lock:
            return [i for i in self.targets() if self.devices[i].online and i not in out]

    def show_running(self) -> bool:
        with self.lock:
            locked = self.locked_ids()      # (a light you leave alone may play it by itself: that isn't the show)
            return any(st.on and st.mode == "effect" and st.effect == "music_show"
                       for i, st in self.states.items() if i in self.devices and i not in locked)

    def start_show(self, save: bool = True) -> None:
        """(save=False: an automatic look, automations.py: for now only, so that quitting or a crash
        while it runs brings your own look back next time, not the automatic one.)"""
        with self.saying("Light show on"):
            self._apply({i: {"on": True, "mode": "effect", "effect": "music_show"} for i in self.show_lights()},
                        preset="", save=save)

    def stop_show(self) -> None:
        with self.lock:
            running = [i for i, st in self.states.items()
                       if i in self.devices and st.mode == "effect" and st.effect == "music_show"
                       and i not in self.locked_ids()]
        with self.saying("Light show off"):
            self._apply({i: {"mode": "color"} for i in running}, preset="")

    def toggle_show(self) -> None:
        self.stop_show() if self.show_running() else self.start_show()

    def looks(self) -> dict[str, dict]:
        """How every light looks now, to put back later with restore_looks. Lights you leave alone
        aren't in it: nothing automatic puts them back (or takes their changes for yours), and
        Undo doesn't touch them."""
        with self.lock:
            locked = self.left_alone_ids()
            return {i: st.to_dict() for i, st in self.states.items() if i in self.devices and i not in locked}

    def restore_looks(self, looks: dict[str, dict], preset: str, own=()) -> None:
        """Put the looks from looks() back (on or off too), as one change. `own`: lights the caller
        itself changed (a focus break, a breathing exercise): they come back even when you've locked
        them since, or they would stay in that look for good."""
        with self.lock:
            now = {i: st.to_dict() for i, st in self.states.items() if i in self.devices}
            locked = self.left_alone_ids()
        todo = {i: look for i, look in looks.items() if i in now and now[i] != look}
        kept = {i: look for i, look in todo.items() if i not in locked or i in own}
        if todo and not kept:
            return
        with self.saying("Lights put back"):
            self._apply(kept, preset=preset, by_hand=True)    # (the locked ones are left out above, unless they're the caller's)

    def game_lights(self, effect: str = "game_cs2", save: bool = True) -> None:
        """The lights of the show play along with the game."""
        with self.saying("Game lights"):
            self._apply({i: {"mode": "effect", "effect": effect} for i in self.show_lights()}, preset="", save=save)

    def screen_sync(self, effect: str = "screen", save: bool = True) -> None:
        """The lights of the show follow the screen (each the part where it sits on the stage);
        "screen_sound": and flash with the game's shots and explosions."""
        with self.saying("Screen sync"):
            self._apply({i: {"mode": "effect", "effect": effect} for i in self.show_lights()}, preset="", save=save)

    # ---- away: lights off while you're away (away.py) -----------------------------------------

    def touches(self, dev_id: str) -> int:
        """How often a light was changed this session: to see whether anything else changed it."""
        with self.lock:
            return self._touches.get(dev_id, 0)

    def away_off(self, scope: str) -> dict[str, int]:
        """Switch off the lights in `scope` ("pc" or "all") that are on, without saving that.
        Returns them, each with its change count right after (to see later whether anything
        else changed it)."""
        with self.lock:
            # (a light you leave alone stays on: a reading lamp isn't switched off because the PC locks)
            ids = [i for i in self.targets() if i in self.states and self.states[i].on
                   and (scope == "all" or self.devices[i].group == "pc")]
            preset = self.config["settings"].get("active_preset", "")
        if ids:
            # Lights the sleep timer was fading go off at their own brightness: back as they were.
            own = self.sleep.release(ids)
            looks = self.breathe.release(ids)       # (lights that were breathing go off in the look they had before it)
            looks.update(self.newyear.release(ids))   # (and the ones that counted down to the new year)
            with self.saying("Lights off while you're away"):
                self._apply({i: {**looks.get(i, {}), "on": False, **({"brightness": own[i]} if i in own else {})} for i in ids},
                            preset=preset, save=False)
        with self.lock:
            return {i: self._touches.get(i, 0) for i in ids}

    def away_back(self, off: dict[str, int]) -> list[str]:
        """Switch the lights from away_off on again, except ones changed since."""
        with self.lock:
            ids = [i for i, n in off.items() if i in self.devices and self._touches.get(i, 0) == n]
            preset = self.config["settings"].get("active_preset", "")
        if ids:
            # (An automatic look, or Someone's home, may be on these lights: they come back on in it,
            # but it isn't saved as your own look. They went off without saving, so nothing needs saving.)
            automatic = bool(self.automations.active or self.presence.active)
            with self.saying("Lights back on"):
                self._apply({i: {"on": True} for i in ids}, preset=preset, save=not automatic)
        return ids

    def wait_applied(self, ids: list[str], timeout: float) -> bool:
        """Wait (at most `timeout` s) until these lights have their new state."""
        deadline = time.monotonic() + timeout
        while any(self.workers[i].busy for i in ids if i in self.workers):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def automatic_switch(self, id_: str, on: bool, api) -> None:
        """A switch or Stop in "What's switched on" (overview.switch), with the window's own calls."""
        with self._switch_lock:
            overview.switch(self, api, self._switched_off, id_, on)

    def set_obs_scenes(self, scenes) -> None:
        """Setup → Automatic → OBS: a look per scene (automations.py), checked."""
        if not isinstance(scenes, dict):
            raise ValueError("Choose a look for each scene")
        self.config["settings"]["obs_scenes"] = obs.clean_scenes(scenes, self.preset_names())
        self.config.save_soon()
        self._changed()

    def set_app_looks(self, items) -> None:
        """Setup → Automatic → Apps: a look while an app is open (automations.py)."""
        # (an app whose preset is gone keeps that choice while you change another one: it is fixed one at a time)
        kept = [str(a.get("action", ""))[7:] for a in self.config.data.get("app_looks") or []
                if isinstance(a, dict) and str(a.get("action", "")).startswith("preset:")]
        self.config.data["app_looks"] = clean_app_looks(items, self.preset_names() + kept)
        self.config.save_soon()
        self._changed()

    # ---- schedules: presets, on, off or the show at set times ---------------------------------

    # Where sunrise and sunset come from (tests swap it): day -> ("HH:MM", "HH:MM"), "" = none.
    sun_times = SUN.times

    # How much later than its time an entry may run ("leeway", minutes; none = exactly, the default). Only later,
    # never earlier: a sunset light isn't on before the sun is down and a wake-up is never ready before the
    # time you set. The minute is picked once a day (schedule_shift), so lights don't switch at the exact same
    # minute every evening.
    LEEWAY_CHOICES = (5, 15, 30, 60)

    @classmethod
    def schedule_leeway(cls, s: dict) -> int:
        """The leeway of an entry in minutes, 0 when it has none (or an unknown value, from a hand-edited file)."""
        value = s.get("leeway", 0)
        return value if isinstance(value, int) and not isinstance(value, bool) and value in cls.LEEWAY_CHOICES else 0

    @classmethod
    def schedule_shift(cls, s: dict, day: datetime.datetime) -> int:
        """The minutes (0..leeway) an entry is later than its time on `day`. Worked out from the entry and the
        day alone with a hash, not from random state: the same day gives the same minute, also after a restart,
        and another day gives another. Changing the weekdays doesn't move today's minute; the time, the
        action, the lights or the leeway do."""
        leeway = cls.schedule_leeway(s)
        if not leeway:
            return 0
        sun = s.get("time") in ("sunrise", "sunset")
        seed = "|".join([str(s.get("time", "")), str(int(s.get("offset", 0)) if sun else 0), str(s.get("date") or ""),
                         str(s.get("action", "")), str(s.get("lights", "all")), str(leeway), day.date().isoformat()])
        return int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest()[:8], "big") % (leeway + 1)

    def schedule_minute(self, s: dict, day: datetime.datetime, shifted: bool = True) -> int | None:
        """The minute of the day (0..1439) a schedule happens on `day`; None when it follows a
        sun time that doesn't happen that day. Sun times with their offset stay within the day. With a
        leeway the minute is later by that day's shift (schedule_shift), at most 23:59: the entry still
        happens on its own day. `shifted=False` is the minute you set."""
        kind = s.get("time", "")
        if kind in ("sunrise", "sunset"):
            at = self.sun_times(day)[0 if kind == "sunrise" else 1]
            if not at:
                return None
            minute = min(1439, max(0, int(at[:2]) * 60 + int(at[3:5]) + int(s.get("offset", 0))))
        else:
            minute = int(kind[:2]) * 60 + int(kind[3:5])
        return min(1439, minute + self.schedule_shift(s, day)) if shifted else minute

    def schedule_today_text(self, s: dict, now: datetime.datetime) -> str:
        """For the window, an entry with a leeway: when it really happens next, "Today at 23:12", "Tomorrow at
        23:07" or "Friday at 23:21" (a wake-up: "Today at 06:42, ready at 07:12"). "" without a leeway, or when
        it has no day coming up."""
        if not self.schedule_leeway(s):
            return ""
        date, wake = s.get("date"), wake_minutes(s)
        days = s["days"] if isinstance(s.get("days"), list) else range(7)
        for ahead in range(400 if date else 8):
            day = now + datetime.timedelta(days=ahead)
            if date:
                if not schedule_dates.matches(str(date), day.date()):
                    continue
            elif day.weekday() not in days:
                continue
            minute = self.schedule_minute(s, day)
            if minute is None:
                continue
            word = "Today" if ahead == 0 else "Tomorrow" if ahead == 1 else _WEEKDAYS[day.weekday()]
            if wake:
                start = max(0, minute - wake)
                return f"{word} at {start // 60:02d}:{start % 60:02d}, ready at {minute // 60:02d}:{minute % 60:02d}"
            return f"{word} at {minute // 60:02d}:{minute % 60:02d}"
        return ""

    def schedule_today_texts(self, now: datetime.datetime | None = None) -> list[str]:
        """schedule_today_text for each entry in the list, in its order (what the window shows under each row)."""
        now = now or datetime.datetime.now()
        out = []
        for s in self.config.data.get("schedules") or []:
            try:
                out.append(self.schedule_today_text(s, now))
            except Exception:       # (one damaged entry: no text for it, the others still have theirs)
                out.append("")
        return out

    def set_schedules(self, items, now: datetime.datetime | None = None) -> None:
        clean = []
        today = now or datetime.datetime.now()
        skips = set()       # (a skip is kept only for the entry it was set on, as it was)
        for s in self.config.data.get("schedules") or []:
            try:
                if isinstance(s, dict) and s.get("skip"):
                    skips.add((self._moment_key(s), s["skip"]))
            except (TypeError, ValueError):       # (a damaged entry in the file: its skip is just not kept)
                pass
        known_once = {str(s["date"]) for s in self.config.data.get("schedules") or []
                      if isinstance(s, dict) and s.get("date")}      # (a missed "once" entry stays, a new one for a past day is refused)
        for s in items or []:
            t = str(s.get("time", ""))
            offset = 0
            if t in ("sunrise", "sunset"):
                offset = s.get("offset", 0)
                if isinstance(offset, bool) or not isinstance(offset, int) or not -180 <= offset <= 180:
                    raise ValueError("Minutes before or after sunrise or sunset must be a whole number, at most 180")
            elif not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError(f"{t or 'A time'} isn't a time of day (like 23:30), sunrise or sunset")
            action = str(s.get("action", ""))
            if action not in SCHEDULE_ACTIONS and not action.startswith("preset:"):
                raise ValueError("Choose what should happen")
            lights = self._schedule_lights_field(s.get("lights", "all")) if action in ("on", "off") else "all"
            over = self._schedule_over_field(s.get("over", 0), action)
            then = self._schedule_then_field(s.get("then", ""), action)
            leeway = s.get("leeway", 0)
            if leeway is None:
                leeway = 0
            if isinstance(leeway, bool) or not isinstance(leeway, int) or leeway not in (0, *self.LEEWAY_CHOICES):
                raise ValueError("Choose exactly, or up to 5, 15, 30 or 60 minutes later")
            days = sorted({int(d) for d in s.get("days", range(7)) if 0 <= int(d) <= 6})
            item = {"time": t, "days": days, "action": action, "enabled": bool(s.get("enabled", True))}
            if leeway:
                item["leeway"] = leeway       # (exactly is the default: an entry for it keeps the old shape)
            if t in ("sunrise", "sunset"):
                item["offset"] = offset
            if lights != "all":
                item["lights"] = lights       # (all lights is the default: an entry for it keeps the old shape)
            if over:
                item["over"] = over           # (now is the default: an entry for it keeps the old shape)
            if then:
                item["then"] = then
            extra = schedule_dates.clean_entry_fields(s, today.date(), known_once)
            if extra:
                item["days"] = list(range(7))       # (a date entry has no weekdays)
                item.update(extra)
            skip = s.get("skip")
            if skip and item["enabled"] and not schedule_dates.once_day(str(item.get("date", ""))):
                if self._clean_skip(skip, today.date()) and (self._moment_key(item), skip) in skips:
                    item["skip"] = skip       # (one in the past is dropped, and so is one for an entry whose time or days changed since)
            clean.append(item)

        def when(s):    # in order of when they happen today (at the time you set, so the list doesn't reshuffle every day); a sun time that doesn't happen today goes last
            m = self.schedule_minute(s, today, shifted=False)
            return (m is None, m or 0)
        self.config.data["schedules"] = sorted(clean, key=when)
        self.config.save_soon()
        self._changed()

    # ---- skip the next one: an entry's next moment doesn't run, then it is normal again --------------
    #
    # A skip is the day the entry is due, "skip": "2026-12-01", kept on the entry itself so it survives
    # a restart. The day is the entry's own day (the one its weekday or date matches), also for a wake-up
    # that starts the evening before. skip_next_schedule() sets it; set_schedules() keeps it only while the
    # entry's time and days are what they were; due_schedules() honors it and then clears it.

    @staticmethod
    def _clean_skip(value, today: datetime.date) -> bool:
        """Whether `value` is a day, "YYYY-MM-DD", that is today or still to come."""
        try:
            return isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value) is not None \
                and datetime.date.fromisoformat(value) >= today
        except ValueError:
            return False

    @staticmethod
    def _moment_key(s: dict) -> tuple:
        """What decides when an entry happens: its time (with the sun offset), days or date, how
        early a wake-up starts and its leeway. A skip belongs to this; the action or the lights can change under it."""
        sun = s.get("time") in ("sunrise", "sunset")
        return (str(s.get("time")), int(s.get("offset", 0)) if sun else 0, tuple(sorted(s.get("days", range(7)))),
                str(s.get("date") or ""), wake_minutes(s), DeviceManager.schedule_leeway(s))

    @classmethod
    def _identity(cls, s: dict) -> tuple:
        """An entry as the window saw it: its moment, what it does and for which lights."""
        return (*cls._moment_key(s), str(s.get("action", "")), str(s.get("lights", "all")),
                str(s.get("over", 0)), str(s.get("then", "")))

    def schedule_moments(self, s: dict, now: datetime.datetime, started: bool = False):
        """The coming moments of one entry, in order, as (day, start, at): `day` is the day the entry
        is due, `at` its time and `start` when it begins (a wake-up starts earlier, so just after
        midnight that's the evening before). Only moments that start after `now`, or with `started`
        whose time is after `now` (a wake-up that has begun still counts). A weekday entry looks a
        week ahead, a date entry a year."""
        date = s.get("date")
        if date and s.get("ran"):
            return
        wake = wake_minutes(s)
        days = s["days"] if isinstance(s.get("days"), list) else range(7)
        for ahead in range(400 if date else 8):
            day = now + datetime.timedelta(days=ahead)
            if date:
                if not schedule_dates.matches(str(date), day.date()):
                    continue
            elif day.weekday() not in days:
                continue
            minute = self.schedule_minute(s, day)
            if minute is None:
                continue
            at = day.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(minutes=minute)
            start = at - datetime.timedelta(minutes=wake)
            if (at if started else start) > now:
                yield day.date(), start, at

    def _schedule_for(self, index, entry, nothing: str) -> dict:
        """The entry the window means: the one at `index` when it is still what the window saw, else the
        only one that looks like it. The list may have changed between drawing it and the click; then
        nothing is touched, and `nothing` says so."""
        items = self.config.data.get("schedules") or []
        if not isinstance(entry, dict):
            raise ValueError(nothing)
        try:
            want = self._identity(entry)
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(items) and self._identity(items[index]) == want:
                return items[index]
            same = [s for s in items if isinstance(s, dict) and self._identity(s) == want]
        except (TypeError, ValueError, KeyError):
            raise ValueError(nothing) from None
        if len(same) != 1:
            raise ValueError(nothing)
        return same[0]

    def skip_next_schedule(self, index, entry, now: datetime.datetime | None = None) -> dict:
        """Make an entry's next moment not run. Answers {"skip": "2026-12-01"}, the day it skips; or
        {"paused": True} for an entry for one date ("once"): it has just that one moment, so skipping
        it pauses it (the switch brings it back). A paused entry has nothing to skip."""
        s = self._schedule_for(index, entry, "The schedule changed, so nothing was skipped. Look at the list again.")
        if not s.get("enabled", True):
            raise ValueError("This entry is switched off, so it doesn't run anyway. Switch it on first.")
        now = now or datetime.datetime.now()
        if schedule_dates.once_day(str(s.get("date") or "")):
            if s.get("ran"):
                raise ValueError("That entry has already run.")
            s["enabled"] = False
            result = {"paused": True}
        else:
            day = next((d for d, _start, _at in self.schedule_moments(s, now)), None)
            if day is None:
                raise ValueError("This entry has no next time to skip.")
            s["skip"] = day.isoformat()
            result = {"skip": s["skip"]}
        self.config.save_soon()
        self._changed()
        return result

    def unskip_schedule(self, index, entry) -> None:
        """Take a skip back: the entry's next moment runs after all."""
        s = self._schedule_for(index, entry, "The schedule changed, so nothing was changed. Look at the list again.")
        if s.pop("skip", None) is not None:
            self.config.save_soon()
            self._changed()

    # ---- "later": one schedule entry for one date, made from Ctrl+K ("at 21:00 cozy", "in 20 min off") ----
    #
    # The window works out the date and time and sends them here as text, "2026-12-01T21:00". This adds
    # the entry for that date (a "once" entry: it runs then and afterwards says "Ran on ...") through
    # set_schedules, so everything about an entry is checked in the one place. The limit is a week
    # ahead: Ctrl+K is for "later tonight" and "tomorrow morning"; a date further away is a schedule
    # you want to see and name, which Setup -> Schedule is for. A time that has passed is refused.

    ONCE_AHEAD_DAYS = 7

    def add_once_schedule(self, when, action, lights="all", now: datetime.datetime | None = None) -> dict:
        """Add an entry that runs once at `when` ("2026-12-01T21:00", to the minute) and answer it as saved (the
        window gives it back to take it away again). `action` is any schedule action (a preset must exist);
        `lights` only means something for "on" and "off". A wake-up is ready at `when`, so it starts earlier
        and that start must still be to come."""
        now = now or datetime.datetime.now()
        if not isinstance(when, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", when.strip()):
            raise ValueError("Say when as a date and a time, like 2026-12-01T21:00")
        try:
            at = datetime.datetime.strptime(when.strip(), "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("That isn't a real date and time") from None
        if not isinstance(action, str):
            raise ValueError("Choose what should happen")
        if action.startswith("preset:"):
            if action[7:] not in self.preset_names():
                raise ValueError(f"There's no preset called {action[7:][:40]}")
        elif action not in SCHEDULE_ACTIONS:
            raise ValueError("Choose what should happen")
        if not isinstance(lights, str):
            raise ValueError("Choose which lights: all, the PC's, the room's or one of your groups")
        if action in ("on", "off"):
            lights = self._schedule_lights_field(lights)
            if lights.startswith("group:") and self.find_group(lights[6:]) is None:
                raise ValueError(f"There's no group called {lights[6:]}")
        elif lights.strip() not in ("", "all"):
            raise ValueError("Only switching lights on or off can choose which lights")
        else:
            lights = "all"
        this_minute = now.replace(second=0, microsecond=0)
        start = at - datetime.timedelta(minutes=wake_minutes({"action": action}))
        if start <= this_minute:
            raise ValueError("That wake-up would have to start before now: choose a later time" if start != at
                             else "That time has already passed")
        if at - this_minute > datetime.timedelta(days=self.ONCE_AHEAD_DAYS):
            raise ValueError(f"That's more than {self.ONCE_AHEAD_DAYS} days away. Use Setup, Schedule for a date further ahead")
        entry = {"time": f"{at:%H:%M}", "days": list(range(7)), "action": action, "enabled": True, "date": f"{at:%Y-%m-%d}"}
        if lights != "all":
            entry["lights"] = lights
        items = [dict(s) for s in self.config.data.get("schedules") or [] if isinstance(s, dict)]
        if any(self._identity(s) == self._identity(entry) and not s.get("ran") for s in items):
            raise ValueError("You already have that scheduled")
        self.set_schedules(items + [entry], now=now)
        saved = next(s for s in self.config.data["schedules"] if self._identity(s) == self._identity(entry) and not s.get("ran"))
        return dict(saved)

    def remove_once_schedule(self, entry) -> None:
        """Take back what add_once_schedule made: remove that entry (as it answered it) when it is still there
        and hasn't run. If the list changed since, or it has run, nothing is removed and the message says so."""
        gone = "That schedule is already gone, so nothing was removed. Look at the list in Setup"
        s = self._schedule_for(None, entry, gone)
        if not schedule_dates.once_day(str(s.get("date") or "")):
            raise ValueError(gone)
        if s.get("ran"):
            raise ValueError("That schedule has already run")
        items = self.config.data["schedules"]
        del items[next(i for i, x in enumerate(items) if x is s)]
        self.config.save_soon()
        self._changed()

    def _schedule_lights_field(self, value) -> str:
        """The "lights" of an on or off entry, checked: "all", "pc", "room" or "group:<name>". A group
        that isn't there (any more) is accepted: the entry then runs on nothing and the window shows
        it, so the rest of the schedule can still be saved and the entry fixed."""
        bad = "Choose which lights: all, the PC's, the room's or one of your groups"
        if not isinstance(value, str):
            raise ValueError(bad)
        value = value.strip()
        if value in ("all", "pc", "room"):
            return value
        if value.startswith("group:") and value[6:].strip():
            name = value[6:].strip()
            if len(name) > GROUP_NAME:
                raise ValueError(f"A group name can be {GROUP_NAME} letters at most")
            return "group:" + (self.find_group(name) or name)
        raise ValueError(bad)

    @staticmethod
    def _schedule_over_field(value, action: str) -> int:
        """The "over" of a preset entry, checked: 0 (now, the default) or the minutes the lights take to
        glide into the preset (glide.CHOICES). Only a preset can be reached slowly."""
        if isinstance(value, bool) or not isinstance(value, int) or value not in (0, *GLIDE_CHOICES):
            raise ValueError("Choose now, or 5, 15, 30 or 60 minutes for a slow change")
        if value and not action.startswith("preset:"):
            raise ValueError("Only a preset can change slowly")
        return value

    @staticmethod
    def _schedule_then_field(value, action: str) -> str:
        """The "then" of a wake-up entry, checked: "" (nothing, the default) or the name of the preset the
        lights glide into after the wake-up. A preset that is gone (any more) is accepted: the row says so
        and the wake-up just ends, so the rest of the schedule can still be saved and the entry fixed."""
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("Choose a preset for after the wake-up, or nothing")
        value = value.strip()
        if value and not action.startswith("wake:"):
            raise ValueError("Only a wake-up can end on a preset")
        if len(value) > 200:
            raise ValueError("That preset name is too long")
        return value

    @staticmethod
    def schedule_name(s: dict) -> str:
        """A schedule's time for the log: "23:00", "sunset-30", "sunrise+15", "sunset"; with what it
        does when that isn't plain: "23:00 fade off 30 min", "23:30 room off", "23:30 Desk on"."""
        name = DeviceManager._schedule_time_name(s)
        action, lights = str(s.get("action", "")), str(s.get("lights", "all"))
        if action.startswith("sleep:"):
            return f"{name} fade off {action[6:]} min"
        if action.startswith("preset:") and s.get("over"):
            return f"{name} over {s['over']} min"
        if action.startswith("wake:") and s.get("then"):
            return f"{name} then {s['then']}"
        if action in ("on", "off") and lights != "all":
            who = {"pc": "PC", "room": "room"}.get(lights) or lights[6:]
            return f"{name} {who} {action}"
        return name

    @staticmethod
    def _schedule_time_name(s: dict) -> str:
        off = s.get("offset", 0) if s.get("time") in ("sunrise", "sunset") else 0
        name = f"{s['time']}{off:+d}" if off else str(s["time"])
        early = wake_minutes(s)
        if early:   # a wake-up starts earlier: "07:00 (wake-up from 06:30)"
            t = str(s["time"])
            if re.fullmatch(r"\d\d:\d\d", t):
                start = max(0, int(t[:2]) * 60 + int(t[3:5]) - early)
                name += f" (wake-up from {start // 60:02d}:{start % 60:02d})"
            else:
                name += f" (wake-up {early} min early)"
        return name

    def _scheduler(self) -> None:
        """Every 15 s: run what's due. A time missed by more than two minutes (the PC was asleep)
        is skipped rather than run late."""
        fired: dict[str, datetime.date] = {}
        while not self._stop.wait(15):
            try:
                self.run_schedules(datetime.datetime.now(), fired)
            except Exception:           # (never the end of every schedule: the next round tries again)
                log.exception("Schedules: a round failed")

    def run_schedules(self, now: datetime.datetime, fired: dict) -> None:
        """Run what's due at `now`. While Someone's home mode is on they are skipped (still marked
        as done for today): a schedule switches every light or a preset on, and that would break
        the evening the mode plays, and nobody is home to need it."""
        for s in self.due_schedules(now, fired):
            if self.presence.active:
                log.info("Schedule %s skipped: Someone's home mode is on", self.schedule_name(s))
                continue
            log.info("Schedule %s: %s", self.schedule_name(s), s["action"])
            try:
                with self.cause(f"Schedule {self.schedule_name(s)}"):
                    more = {k: s[k] for k in ("over", "then") if s.get(k)}     # (a slow change, a wake-up's preset)
                    if s.get("lights", "all") == "all":
                        self.run_action(s["action"], **more)
                    else:
                        self.run_action(s["action"], str(s["lights"]), **more)
            except Exception:
                log.exception("Schedule %s failed", self.schedule_name(s))

    def due_schedules(self, now: datetime.datetime, fired: dict) -> list[dict]:
        """The schedules to run at `now` (each once a day; `fired` remembers which ran when).
        Entries for a date (schedule_dates.py) come last, so they win over a weekday entry due in
        the same round; a "once" entry is marked as ran in the settings when it is due."""
        due = []
        for s in list(self.config.data.get("schedules") or []):
            try:
                if s.get("skip") and not self._clean_skip(s["skip"], now.date()):
                    s.pop("skip")         # (a skip for a day that has passed: the entry is normal again)
                    self.config.save_soon()
                    self._changed()
                if not s.get("enabled", True):
                    continue
                date = s.get("date")
                if date and s.get("ran"):
                    continue              # (a "once" entry that has run)
                wake = wake_minutes(s)    # a wake-up starts earlier ...
                key = f"{self.schedule_name(s)} {s['action']}" + (f" {date}" if date else "")
                late = None
                for ahead in (0, 1):      # ... and just after midnight that's the evening before: tomorrow's schedule
                    day = now + datetime.timedelta(days=ahead)
                    if date:
                        if not schedule_dates.matches(str(date), day.date()):
                            continue
                    elif day.weekday() not in s.get("days", range(7)):
                        continue
                    minute = self.schedule_minute(s, day)
                    if minute is None or (minute - wake >= 0) != (ahead == 0):
                        continue
                    start = day.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(minutes=minute - wake)
                    late = (now - start).total_seconds()
                    if 0 <= late < 120:
                        break
            except Exception:           # (one damaged entry, from a hand-edited or old file: skip it, not every schedule)
                log.warning("Schedule skipped, it can't be read: %r", s)
                continue
            if late is not None and 0 <= late < 120 and fired.get(key) != day.date():
                fired[key] = day.date()      # (the day it is for, not today: with a leeway the evening-before start of tomorrow and the start after midnight today are two wake-ups)
                if s.get("skip") == day.date().isoformat():
                    s.pop("skip")          # (this was the moment you skipped: from now on it runs as usual)
                    self.config.save_soon()
                    self._changed()
                    log.info("Schedule %s skipped: skipped by you", self.schedule_name(s))
                    continue
                due.append(s)
                if date and schedule_dates.once_day(str(date)):
                    s["ran"] = str(date)  # (saved now: after a restart it doesn't run again)
                    self.config.save_soon()
                    self._changed()
        return sorted(due, key=lambda s: bool(s.get("date")))

    def run_action(self, action: str, lights: str = "all", over: int = 0, then: str = "") -> None:
        if action in ("off", "on"):
            self._schedule_power(action == "on", lights)
        elif action.startswith("sleep:"):
            try:
                self.sleep.start(int(action[len("sleep:"):]))       # (the same fade as the sleep timer you start by hand)
            except ValueError as e:
                log.info("Schedule fade off: nothing started: %s", e)     # (no light is on: nothing to fade)
        elif action == "show":
            self.start_show()
        elif action.startswith("preset:"):
            if over:
                self.glide.start(action[len("preset:"):], over * 60)     # (the lights glide there: glide.py)
            else:
                self.apply_preset(action[len("preset:"):])
        elif action.startswith("wake:"):
            self.wake.start(int(action[len("wake:"):]), then=then)

    def _schedule_power(self, on: bool, lights: str) -> None:
        """A schedule's on or off for all lights, the PC's, the room's or one of your groups. Lights
        you leave alone stay as they are. A group that is gone, or has no light to switch right now,
        does nothing and says so in the log."""
        word = "on" if on else "off"
        if lights == "all":
            self.set_power_all(on)
        elif lights in ("pc", "room"):
            self.set_power_group(lights, on)
        elif lights.startswith("group:"):
            name = lights[6:]
            if self.find_group(name) is None:
                log.warning("Schedule: the group %s is gone, so nothing was switched %s", name, word)
                return
            try:
                self.set_group_power(name, on)
            except ValueError as e:
                log.info("Schedule: nothing switched %s in %s: %s", word, name, e)
        else:
            log.warning("Schedule: don't know the lights %r, nothing switched", lights)

    def resume_after_shutdown_called_off(self) -> None:
        """Windows asked to shut down, the lights went off and the effects stopped, and then it didn't
        (app.py): the effects run again and every light gets its own state back."""
        self.lights_off_for_shutdown = False
        self.engine.restart()
        with self.lock:
            again = [(self.workers[i], self.micmute.effective(i, st)) for i, st in self.states.items()
                     if i in self.workers and i in self.devices]     # (the red of the mute and the glow come back with them)
        for worker, st in again:
            worker.submit(st, instant=True)
        self._changed()

    def lights_off_now(self, pc: bool = True, room: bool = True) -> None:
        """Windows is shutting down: switch the lights off right away. Their saved state stays
        as it is, so they come back as they were next time. Runs on the shutdown thread: no new
        threads and no unbounded waits, so it can never hold up the shutdown. The room lights go
        first, while the network is surely still up; each needs only one quick request."""
        self.lights_off_for_shutdown = True
        self.engine.stop()
        if room:
            self._group_off_now("room", "room lights", budget=1.5)
        if pc:
            self._group_off_now("pc", "PC lights", budget=3.0)

    def _group_off_now(self, group: str, label: str, budget: float) -> None:
        deadline = time.monotonic() + budget
        done = 0
        left = self.left_alone_ids()      # (a light you leave alone stays on when Windows shuts down too, and so does a bedtime lamp)
        targets = [d for d in list(self.devices.values()) if d.group == group and d.online and d.id not in left]
        for dev in targets:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if not dev.lock.acquire(timeout=min(1.0, left)):
                log.warning("Shutdown: %s was busy, skipped", dev.name)
                continue
            try:
                dev.streaming = False
                if is_network(dev):   # when a network light doesn't answer, don't wait long
                    dev.power_off(timeout=max(0.2, min(1.0, deadline - time.monotonic())))
                else:
                    dev.power_off()
                done += 1
            except Exception as e:
                log.warning("Shutdown: switching %s off failed: %s", dev.name, e)
            finally:
                dev.lock.release()
        for dev in targets:  # graphics card and keyboard write on their own threads
            wait = getattr(dev, "wait_written", None)
            if wait:
                wait(max(0.0, deadline - time.monotonic()))
        log.info("Shutdown: switched off %d of %d %s", done, len(targets), label)

    def rename(self, dev_id: str, name: str) -> None:
        name = name.strip()
        dev = self.devices[dev_id]
        if name:
            self.config["names"][dev_id] = name
            dev.name = name
        else:
            self.config["names"].pop(dev_id, None)
            dev.name = getattr(dev, "reported_name", dev.name)
        self.config.save_soon()
        self._changed()

    # ---- balance: white balance and brightness at 100% per light -----------------------------

    def _balance_device(self, dev: Device) -> None:
        b = self.balance(dev.id)
        dev.set_balance(b["warmth"], b["max"], b["order"])

    # ---- how lights change: instantly, smoothly or slowly ----------------------------------------

    def glide_seconds(self) -> float:
        return GLIDES.get(self.config["settings"].get("glide") or "smooth", GLIDES["smooth"])

    def set_glide(self, how: str) -> None:
        """"instant", "smooth" or "slow": how long a new look takes on every light from now on."""
        if how not in GLIDES:
            raise ValueError("Choose how your lights change from the list")
        self.config["settings"]["glide"] = how
        self.config.save_soon()
        seconds = GLIDES[how]
        with self.lock:
            for dev in self.devices.values():
                dev.glide = dev.moment = seconds
        self._changed()

    def use_white(self) -> bool:
        """"Use the white LEDs of lights that have them" (Setup → Lights): on unless switched off."""
        return self.config["settings"].get("white_leds", True) is not False

    def set_white_leds(self, on: bool) -> None:
        """Whites go to the white LEDs of lights that have them (on), or are always mixed from red, green
        and blue as before (off). The lights that show a plain color are sent it again, so the change is seen."""
        self.config["settings"]["white_leds"] = bool(on)
        self.config.save_soon()
        again = []
        with self.lock:
            for dev in self.devices.values():
                dev.use_white = bool(on)
                shown = self.micmute.effective(dev.id, self.states.get(dev.id)) if dev.white_range else None
                worker = self.workers.get(dev.id)
                if worker is not None and shown is not None and shown.on and shown.mode == "color" and not shown.pulse:
                    again.append((worker, shown))      # (only a steady color: a light's own effect would start over, an off light has no white to change)
        for worker, shown in again:      # (a plain color is sent again so you see the change at once; an effect needs nothing)
            worker.submit(shown, instant=True)
        self._changed()

    def balance(self, dev_id: str) -> dict:
        """What is set for this light: {"warmth": -50..50, "max": 20..100, "order": "RGB"} (0, 100
        and RGB when nothing is)."""
        b = self.config.data.get("balance", {}).get(dev_id)
        try:
            out = {"warmth": max(-WARMTH_RANGE, min(WARMTH_RANGE, int(b["warmth"]))),
                   "max": max(MAX_FLOOR, min(100, int(b["max"])))}
        except (TypeError, KeyError, ValueError):   # (nothing set, or a file edited by hand)
            out = {"warmth": 0, "max": 100}
        order = str(b.get("order", "RGB")).upper() if isinstance(b, dict) else "RGB"
        out["order"] = order if order in COLOR_ORDERS else "RGB"
        return out

    def set_balance(self, dev_id: str, warmth, top) -> None:
        """Save a light's balance and use it from the next color on. A neutral one is not kept.
        Its color order stays as it is."""
        self._save_balance(dev_id, warmth, top, None)

    def set_color_order(self, dev_id: str, order) -> None:
        """Save which order a light's colors are wired in (RGB, GRB, ...). Its balance stays as it is."""
        order = str(order).strip().upper()
        if order not in COLOR_ORDERS:
            raise ValueError(f"'{order}' isn't a color order")
        self._save_balance(dev_id, None, None, order)

    def _save_balance(self, dev_id: str, warmth, top, order) -> None:
        """What is None is left as it was."""
        with self.lock:
            dev = self.devices.get(dev_id)
            if dev is None:
                raise ValueError("That light isn't there any more")
            now = self.balance(dev_id)
            warmth = now["warmth"] if warmth is None else max(-WARMTH_RANGE, min(WARMTH_RANGE, int(round(float(warmth)))))
            top = now["max"] if top is None else max(MAX_FLOOR, min(100, int(round(float(top)))))
            order = now["order"] if order is None else order
            table = self.config.data.setdefault("balance", {})
            if warmth == 0 and top == 100 and order == "RGB":
                table.pop(dev_id, None)
            else:
                table[dev_id] = {"warmth": warmth, "max": top}
                if order != "RGB":
                    table[dev_id]["order"] = order
            self._balance_device(dev)
            shown = self._white.get(dev_id)
            if shown is None:       # (not the white of the balance window: that is what the person looks at)
                shown = self.micmute.effective(dev_id, self.states.get(dev_id))    # (the red of the mute or the glow stays)
            worker = self.workers.get(dev_id)
        self.config.save_soon()
        # What a solid light shows is sent again so you see the change at once; an effect
        # picks the new balance up with its next frame.
        if worker is not None and shown is not None and (dev_id in self._white or shown.mode != "effect"):
            worker.submit(shown, instant=True)
        self._changed()

    def show_white(self, dev_id: str, on: bool) -> None:
        """While a light's Balance window is open: a plain white at its current brightness, to hold
        it against the other lights. Nothing is saved; off puts the light back as it was."""
        self._stop_color_test(dev_id, restore=not on)   # (a running test ends: white takes over, or it's all off)
        with self.lock:
            dev = self.devices.get(dev_id)
            if dev is None:
                raise ValueError("That light isn't there any more")
            worker, state = self.workers.get(dev_id), self.states.get(dev_id)
            if on:
                if not dev.online:
                    raise ValueError(f"{dev.name} isn't answering")
                white = state.patched({"on": True, "mode": "color", "color": "#ffffff"})
                self._white[dev_id] = white
                self.battery.nudge()        # (on battery the white keeps its brightness while the Balance window shows it: battery.py looks again; takes no lock)
            else:
                if self._white.pop(dev_id, None) is None:
                    return
                self.battery.nudge()        # (and its ceiling comes back)
                white = self.micmute.effective(dev_id, state)    # (back to its look, or the red or the glow it should show)
        if worker is not None and white is not None:
            worker.submit(white, instant=True)   # (a change made meanwhile is in self.states: that wins)

    # ---- the color test: red, green, blue, one after the other, to see how a light is wired -----

    TEST_STEP = 1.5    # seconds each color of the test stays on
    TEST_COLORS = (("red", "#ff0000"), ("green", "#00ff00"), ("blue", "#0000ff"))

    def color_test(self, dev_id: str, on: bool) -> None:
        """While a light's Balance window is open: red, then green, then blue (TEST_STEP each) at the
        light's current brightness, then the light goes back as it was. Nothing is saved. Off stops
        it early. It goes through the light's color order, so you can check what you picked."""
        if not on:
            self._stop_color_test(dev_id, restore=True)
            return
        with self.lock:
            dev = self.devices.get(dev_id)
            if dev is None:
                raise ValueError("That light isn't there any more")
            if not dev.online:
                raise ValueError(f"{dev.name} isn't answering")
            if dev_id in self._tests:
                return   # already running
            stop = self._tests[dev_id] = threading.Event()
            self._test_step[dev_id] = self.TEST_COLORS[0][0]   # (so the window never sees "not running" before the first color)
        threading.Thread(target=self._run_color_test, args=(dev_id, stop), name=f"colortest:{dev_id}", daemon=True).start()

    def color_test_step(self, dev_id: str) -> str:
        """"red", "green" or "blue" while the test shows that color on this light; "" when it isn't running."""
        return self._test_step.get(dev_id, "")

    def _run_color_test(self, dev_id: str, stop: threading.Event) -> None:
        try:
            for name, color in self.TEST_COLORS:
                with self.lock:
                    state, worker = self.states.get(dev_id), self.workers.get(dev_id)
                    if stop.is_set() or state is None or worker is None or dev_id not in self.devices:
                        return
                    if dev_id not in self._white:
                        self.battery.nudge()    # (the test colors keep their brightness on battery, like the white: battery.py looks again; takes no lock)
                    shown = self._white[dev_id] = state.patched({"on": True, "mode": "color", "color": color})
                    self._test_step[dev_id] = name
                worker.submit(shown, instant=True)
                if stop.wait(self.TEST_STEP):
                    return
        except Exception:
            log.exception("color test failed")
        finally:
            with self.lock:
                mine = self._tests.get(dev_id) is stop
            if mine:        # (not when it was stopped: whoever stopped it has put the light back)
                self._stop_color_test(dev_id, restore=True)

    def _stop_color_test(self, dev_id: str, restore: bool) -> None:
        with self.lock:
            stop = self._tests.pop(dev_id, None)
            if stop is None:
                return
            stop.set()
            self._test_step.pop(dev_id, None)
            if self._white.pop(dev_id, None) is not None:
                self.battery.nudge()            # (its ceiling comes back: battery.py)
            worker, state = self.workers.get(dev_id), self.states.get(dev_id)
            state = self.micmute.effective(dev_id, state)    # (the red of the mute or the glow comes back after the test)
        if restore and worker is not None and state is not None:
            worker.submit(state, instant=True)

    def set_hidden(self, dev_id: str, hidden: bool) -> None:
        ids = [i for i in self.config["hidden"] if i != dev_id]
        if hidden:
            ids.append(dev_id)
        self.config.data["hidden"] = ids
        self.config.save_soon()
        self._changed()

    def identify(self, dev_id: str, seconds: float = 3.0) -> None:
        """Make one light flash white for a few seconds so you can see which one it is, then put
        it back as it was. Returns at once; the flashing runs on its own thread."""
        with self.lock:
            dev = self.devices.get(dev_id)
            if dev is None:
                raise ValueError("That light isn't there any more")
            if not dev.online:
                raise ValueError(f"{dev.name} isn't answering")
            if dev_id in self._identifying:
                return   # already flashing
            self._identifying.add(dev_id)
        self.battery.nudge()        # (a light that flashes keeps its brightness on battery, or you couldn't find it: battery.py looks again; takes no lock)
        threading.Thread(target=self._flash, args=(dev_id, seconds), name=f"identify:{dev_id}", daemon=True).start()

    def _flash(self, dev_id: str, seconds: float) -> None:
        """The flashing itself: only the light's worker is told; nothing is saved or remembered."""
        try:
            worker, dev = self.workers.get(dev_id), self.devices.get(dev_id)
            if worker is None or dev is None:
                return
            # slow lights (over the network, a few updates a second) flash about once a second
            half = 0.5 if dev.max_fps <= SLOW_FPS else 0.2
            base = self.states[dev_id]
            white = base.patched({"mode": "color", "color": "#ffffff", "brightness": 100, "on": True})
            dark = base.patched({"on": False})
            end = time.monotonic() + seconds
            lit = True
            while time.monotonic() < end and not self._stop.is_set():
                worker.submit(white if lit else dark, instant=True)
                lit = not lit
                if self._stop.wait(min(half, max(0.0, end - time.monotonic()))):
                    break
        finally:
            with self.lock:
                self._identifying.discard(dev_id)
                worker, st = self.workers.get(dev_id), self.states.get(dev_id)
                st = self.micmute.effective(dev_id, st)    # (the red of the mute or the glow, when the light shows one)
            self.battery.nudge()        # (and its ceiling comes back: battery.py)
            if worker is not None and st is not None:
                worker.submit(st, instant=True)   # the light's real state now: a change made meanwhile wins

    def forget(self, dev_id: str) -> None:
        """Remove a network light or hub (it comes back if discovery sees it again)."""
        with self.lock:
            hub = self.hubs.pop(dev_id, None)
            if hub is not None:
                hub.close()
                gone = list(hub.devices)
                if dev_id in self.devices:      # (a WLED that is turning into segments: the one light it still is)
                    gone.append(dev_id)
            else:
                dev = self.devices.get(dev_id)
                if not dev or not is_network(dev):
                    return
                gone = [dev_id]
                for owner in self.hubs.values():     # (a light of a hub, a WLED segment: the hub forgets it too)
                    owner.devices.pop(dev_id, None)
            for i in gone:
                dev = self.devices.pop(i, None)
                if dev is not None:
                    dev.streaming = dev.online = False
                self.drops.forget(i)
                worker = self.workers.pop(i, None)
                if worker is not None:
                    worker.stop()
                self.config["states"].pop(i, None)
                self.nanotouch.forget(i)
                self.config.data["locked"] = [x for x in self.config.data.get("locked") or [] if x != i]
            self.config["devices"].pop(dev_id, None)
        self.config.save_soon()
        self._changed()

    # ---- a WLED with its segments as lights of their own (Setup, Lights: "Use its segments as separate lights") ------
    #
    # Off (the default) a WLED is one light with the id "wled:<mac>". On, it is a hub and each segment is a light
    # with the id "wled:<mac>#seg<n>". What belongs to a light (its look, name, place, groups, presets...) is carried
    # over when the option changes, so nothing is left behind that points at a light that isn't there:
    #   on:  the one light's look, hidden and locked state, balance, place and preset entries go to every segment
    #        (each gets the share of the place its LEDs have); its own name becomes the start of the segments' names.
    #   off: the look, balance and preset entry of the first segment go to the one light; hidden, locked and
    #        "sits out the show" follow the segments; its place is the stretch the segments covered.

    def set_wled_segments(self, dev_id: str, on: bool) -> None:
        """Switch "Use its segments as separate lights" on or off for one WLED controller (its id, "wled:<mac>")."""
        with self.lock:
            entry = self.config["devices"].get(dev_id)
            if not isinstance(entry, dict) or entry.get("kind") != "wled":
                raise ValueError("That isn't a WLED light")
            hub = self.hubs.get(dev_id)
            if bool(on) == (hub is not None):
                return
            if on:
                entry["segments"] = True
                hub = drivers()["wled"].create(dev_id, entry)       # (the one light stays until the hub has connected: _take_over)
                hub.on_lights = lambda lights, hub=hub: self._hub_lights(hub, lights)
                self.hubs[dev_id] = hub
            else:
                self.hubs.pop(dev_id)
                entry.pop("segments", None)
                self._merge_segments(dev_id, hub, entry)
        self.config.save_soon()
        if on:
            self._connect_hub_async(hub)
        else:
            hub.close()
            with self.lock:
                single = self.devices.get(dev_id)
            if single is None:
                single = drivers()["wled"].create(dev_id, entry)
                self._register(single)
            self._connect_async(single)
        self._changed()

    def _take_over(self, hub: Hub) -> None:
        """A WLED hub has connected: the one light it replaces (same id) hands what it has to the segments."""
        if hub.kind != "wled":
            return
        with self.lock:
            dev_id = hub.id
            old = self.devices.get(dev_id)
            news = sorted((d for d in hub.devices.values() if not d.gone), key=lambda d: d.seg_id)
            if not news or not (isinstance(old, wled.WledDevice) or (old is None and self._single_left(dev_id))):
                return
            cfg = self.config.data
            saved, shown = cfg["states"].pop(dev_id, None), self.states.pop(dev_id, None)
            asked = dev_id in self._applied
            for n in news:
                if saved is not None:
                    cfg["states"][n.id] = copy.deepcopy(saved)
                if shown is not None:
                    self.states[n.id] = shown
                if asked:
                    self._applied.add(n.id)
            self._applied.discard(dev_id)
            custom = cfg["names"].pop(dev_id, None)      # (the name you gave the controller starts the names of its segments)
            if custom:
                hub.entry["name"] = custom
                self.config["devices"][hub.id]["name"] = custom
            same = {dev_id: [n.id for n in news]}
            for table in ("hidden", "locked", "show_excluded"):
                if dev_id in (cfg.get(table) or []):
                    cfg[table] = [i for i in cfg[table] if i != dev_id] + same[dev_id]
            for table in ("balance", "show_layout"):
                if table in cfg and dev_id in cfg[table]:
                    value = cfg[table].pop(dev_id)
                    for n in news:
                        part = self._slice_of_place(value, n) if table == "show_layout" else copy.deepcopy(value)
                        if part is not None:
                            cfg[table][n.id] = part
            self._replace_in_groups(same)
            for p in cfg.get("presets") or []:
                held = p.get("states")
                if isinstance(held, dict) and dev_id in held:
                    value = held.pop(dev_id)
                    for n in news:
                        held[n.id] = copy.deepcopy(value)
            self._retarget_light_refs({dev_id: news[0].id})
            worker = self.workers.pop(dev_id, None)
            if worker is not None:
                worker.stop()
            self.devices.pop(dev_id, None)
            self.drops.forget(dev_id)
            if old is not None:
                old.streaming = old.online = False
                old._beat_stop.set()
                old._sock.close()
        hub.sync(hub.link.segs, notify=False)       # (the names now start with the controller's own name)
        self.config.save_soon()

    def _single_left(self, dev_id: str) -> bool:
        """Does the settings file still hold what the one light of this WLED had? (The option went on while the WLED
        didn't answer and Glowstage was closed before it did: there is no one light to hand it over from, but its look,
        groups and place are still there for the segments.)"""
        cfg = self.config.data
        return (any(dev_id in (cfg.get(t) or {}) for t in ("states", "names", "balance", "show_layout"))
                or any(dev_id in (cfg.get(t) or []) for t in ("hidden", "locked", "show_excluded"))
                or any(isinstance(g, dict) and dev_id in (g.get("ids") or []) for g in cfg.get("groups") or [])
                or any(isinstance(p.get("states"), dict) and dev_id in p["states"] for p in cfg.get("presets") or []))

    @staticmethod
    def _slice_of_place(span, seg) -> list | None:
        """The part of a place on the stage (start, end, layer) that a segment covers, by where its LEDs are."""
        try:
            a, b = float(span[0]), float(span[1])
            layer = span[2] if len(span) > 2 else "front"
        except (TypeError, ValueError, IndexError, KeyError):
            return None
        total = max(1, seg.controller_pixels)
        return [round(a + (b - a) * seg.start / total, 3), round(a + (b - a) * seg.stop / total, 3), layer]

    def _merge_segments(self, dev_id: str, hub: Hub, entry: dict) -> None:
        """The option went off: the segment lights become the one light again (called with the lock held)."""
        cfg = self.config.data
        segs = sorted(hub.devices.values(), key=lambda d: d.seg_id)
        live = [d.id for d in segs if not d.gone]
        order = live + [d.id for d in segs if d.gone]
        every = {*order, *(i for i in self.devices if wled.controller_of(i) == dev_id)}
        first = next((i for i in order if i in cfg["states"]), None)
        if first is not None:                                # (its look: the first segment's, else the controller's own when it connects)
            cfg["states"][dev_id] = copy.deepcopy(cfg["states"][first])
            if first in self.states:
                self.states[dev_id] = self.states[first]
        if any(i in self._applied for i in every):
            self._applied.add(dev_id)
        custom = entry.pop("name", None)
        if custom:
            cfg["names"][dev_id] = custom
        for table, joined in (("hidden", all), ("locked", any), ("show_excluded", any)):
            held = cfg.get(table) or []
            mine = [i for i in live if i in held]
            if live and joined(i in held for i in live) and mine:
                cfg[table] = [i for i in held if i not in every and i != dev_id] + [dev_id]
        bal = next((cfg["balance"][i] for i in order if i in cfg.get("balance", {})), None)
        if bal is not None:
            cfg["balance"][dev_id] = copy.deepcopy(bal)
        spans = []
        for i in live:
            try:
                a, b = (float(v) for v in cfg.get("show_layout", {})[i][:2])
                spans.append((min(a, b), max(a, b), cfg["show_layout"][i][2] if len(cfg["show_layout"][i]) > 2 else "front"))
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        if spans:
            cfg["show_layout"][dev_id] = [round(min(s[0] for s in spans), 3), round(max(s[1] for s in spans), 3), spans[0][2]]
        for p in cfg.get("presets") or []:
            held = p.get("states")
            if isinstance(held, dict):
                mine = next((i for i in order if i in held), None)
                if mine is not None:
                    held[dev_id] = held[mine]
        in_groups = {i for g in cfg.get("groups") or [] if isinstance(g, dict) for i in g.get("ids") or []
                     if wled.controller_of(i) == dev_id}
        self._replace_in_groups({i: [dev_id] for i in {*every, *in_groups}})
        self._retarget_light_refs({i: dev_id for i in every})
        for i in every:                                      # (the segment lights are gone from here on)
            dev = self.devices.pop(i, None)
            if dev is not None:
                dev.streaming = dev.online = False
            worker = self.workers.pop(i, None)
            if worker is not None:
                worker.stop()
            self.states.pop(i, None)
            self._applied.discard(i)
            self.drops.forget(i)
        self._scrub_wled_ids(dev_id)

    def _scrub_wled_ids(self, dev_id: str) -> None:
        """Nothing in the settings may point at a segment light of this controller any more."""
        cfg = self.config.data
        mine = lambda i: wled.controller_of(i) == dev_id
        for table in ("states", "names", "balance", "show_layout"):
            for i in [i for i in cfg.get(table) or {} if mine(i)]:
                del cfg[table][i]
        for table in ("hidden", "locked", "show_excluded"):
            if cfg.get(table):
                cfg[table] = [i for i in cfg[table] if not mine(i)]
        for g in cfg.get("groups") or []:
            if isinstance(g, dict) and isinstance(g.get("ids"), list):
                g["ids"] = [i for i in g["ids"] if not mine(i)]
        for p in cfg.get("presets") or []:
            if isinstance(p.get("states"), dict):
                p["states"] = {i: v for i, v in p["states"].items() if not mine(i)}

    def _replace_in_groups(self, replace: dict[str, list[str]]) -> None:
        """In your groups, every light in `replace` is swapped for the lights it maps to, in the same place."""
        for g in self.config.data.get("groups") or []:
            if isinstance(g, dict) and isinstance(g.get("ids"), list):
                g["ids"] = list(dict.fromkeys(n for i in g["ids"] for n in replace.get(i, [i])))

    def _retarget_light_refs(self, replace: dict[str, str]) -> None:
        """Settings that name one light ("light:<id>": the pulse for a program, the sound alerts, ...) follow it."""
        names = {f"light:{old}": f"light:{new}" for old, new in replace.items()}
        names.update(replace)       # (and the settings that hold a light's id as it is: the busy light, the mute light, ...)

        def walk(node):
            items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
            for k, v in list(items):
                if isinstance(v, str) and v in names:
                    node[k] = names[v]
                elif isinstance(v, (dict, list)):
                    walk(v)
        walk(self.config.data.get("settings"))
        walk(self.config.data.get("schedules"))
        # (and the lights that show what this light shows, "Same as another light": in the lights' own looks and in
        # the presets. A light that would end up following itself, as a segment that followed its sibling does when
        # they become one light again, follows nobody.)
        def mend(owner: str, held) -> None:
            old = held.get("follow") if isinstance(held, dict) else getattr(held, "follow", None)
            if isinstance(old, str) and old in replace:
                new = "" if replace[old] in (owner, replace.get(owner)) else replace[old]
                if isinstance(held, dict):
                    held["follow"] = new
                else:
                    held.follow = new
        for owner, held in list((self.config.data.get("states") or {}).items()) + list(self.states.items()):
            mend(owner, held)
        for p in self.config.data.get("presets") or []:
            if isinstance(p, dict) and isinstance(p.get("states"), dict):
                for owner, held in p["states"].items():
                    mend(owner, held)

    def pair(self, dev_id: str) -> None:
        """Pair a light or hub after the user did what its brand asks (press the link button,
        hold the power button, ...); stores the credentials it hands out."""
        target = self.hubs.get(dev_id) or self.devices.get(dev_id)
        if target is None:
            raise ValueError("That light is gone")
        updates = drivers()[target.kind].pair(target)
        entry = self.config["devices"].setdefault(dev_id, {"kind": target.kind, "host": getattr(target, "host", "")})
        entry.update(updates)
        if isinstance(target, Hub):
            target.entry.update(updates)
        self.config.save_now()
        if isinstance(target, Hub):
            self._connect_hub(target)
        else:
            self._connect(target)

    def add_manual(self, kind: str, values: dict | str) -> str:
        """"Add a light by hand": check it with its brand's driver, then add it like a found one."""
        driver = drivers().get(kind)
        if driver is None:
            raise ValueError("Unknown kind of light")
        if isinstance(values, str):
            values = {"host": values}
        found = driver.probe({k: (v.strip() if isinstance(v, str) else v) for k, v in values.items()})
        self._on_discovered(found)
        return found.dev_id

    def search(self) -> None:
        """Look for lights on the network right now."""
        self.discovery.scan_now()

    def resize_zone(self, dev_id: str, index: int, size: int) -> None:
        self.openrgb.save_zone_size(dev_id, index, size)
        self.config.save_soon()
        dev = self.devices[dev_id]
        with self.lock:
            st = self.micmute.effective(dev_id, self.states[dev_id])
        self.workers[dev_id].submit(st)
        dev.error = None
        self._changed()

    def native_options(self, dev_id: str) -> dict:
        dev = self.devices[dev_id]
        return {"effects": dev.native_effects(), "palettes": dev.palettes()}

    # ---- presets ---------------------------------------------------------------------------

    def preset_names(self) -> list[str]:
        return [p["name"] for p in self.config["presets"]]

    def preset_previews(self) -> list[dict]:
        """Name plus the colors/effect to draw each preset's swatch in the UI."""
        out = []
        with self.lock:
            visible = self.visible_ids()
        for p in self.config["presets"]:
            states = [p[k] for k in ("all", "room", "pc") if p.get(k)] or list(p.get("states", {}).values())
            lit = [s for s in states if s.get("on", True)]
            effects = {s.get("effect") for s in lit if s.get("mode") == "effect"}
            colors = []
            for s in lit:
                for key in (("color", "color2") if s.get("mode") == "effect" else ("color",)):
                    c = s.get(key)
                    if c and c not in colors:
                        colors.append(c)
            # (which lights it sets: a user preset may hold only some; None = every light)
            ids = [i for i in visible if i in p["states"]] if "states" in p else None
            some = ids is not None and len(ids) < len(visible)
            out.append({"name": p["name"], "effects": sorted(e for e in effects if e), "colors": colors[:4],
                        "off": not lit, "builtIn": "states" not in p, "yours": preset_is_yours(p),
                        "split": bool(p.get("pc") or p.get("room")),
                        "lights": len(ids) if some else None, "ids": ids if some else None})
        return out

    def preset_patches(self, preset: dict, ids: list[str] | None = None) -> dict[str, dict]:
        """What a preset sets on each light (those in `ids`, default every light a change reaches):
        the light's own entry, else its group's, else the preset's look for all. Lights it sets nothing on are left out."""
        per_device = preset.get("states", {})
        with self.lock:
            groups = {dev_id: self.devices[dev_id].group for dev_id in (self.targets() if ids is None else ids)}
        patches = {dev_id: per_device.get(dev_id) or preset.get(group) or preset.get("all")
                   for dev_id, group in groups.items()}
        # A preset that sets a look without colors of its own (one saved before they existed, or a
        # built-in one) must not show up in the colors the light was given before it.
        patches = {i: ({"my_colors": [], **p} if p and ("mode" in p or "effect" in p) else p) for i, p in patches.items()}
        return {i: p for i, p in patches.items() if p}

    def apply_preset(self, name: str, save: bool = True) -> None:
        preset = next((p for p in self.config["presets"] if p["name"] == name), None)
        if not preset:
            return
        self.glide.cancel()             # (a preset now ends a slow change into another one)
        with self.saying(f"Preset {name}"):
            self._apply(self.preset_patches(preset), preset=name, save=save)
        self.note_preset_used(name)

    # (the tray, the window, a hotkey, the phone and the command line are you; schedules, automatic looks,
    # presets in turn, timers and Home Assistant are not, so "recent" shows what you picked yourself)
    USED_BY = ("Tray", "You, in the window", "Hotkey", "Phone", "Command line")
    RECENT_PRESETS = 6

    def note_preset_used(self, name: str) -> None:
        """Put a preset you applied at the front of the recent list (the tray's Presets menu)."""
        if getattr(self._cause, "text", "") not in self.USED_BY:
            return
        s = self.config["settings"]
        old = [n for n in (s.get("recent_presets") or []) if n != name]
        s["recent_presets"] = ([name] + old)[:self.RECENT_PRESETS]
        self.config.save_soon()

    RECENT_LOOKS = 8    # (the Effects tab shows 4; the rest stand in for looks the lights it is for can't show)

    def note_look_used(self, patch: dict) -> None:
        """Put a look you picked yourself at the front of the recent looks (the Effects tab's "Used last").
        Who counts is as for presets (USED_BY): a preset, a schedule or the light show's own changes don't."""
        look = patch.get("effect")
        if patch.get("mode") != "effect" or getattr(self._cause, "text", "") not in self.USED_BY:
            return
        if look not in EFFECTS or EFFECTS[look].group in ("game", "timer"):
            return
        s = self.config["settings"]
        old = s.get("recent_looks")
        old = [x for x in (old if isinstance(old, list) else []) if isinstance(x, str) and x in EFFECTS and x != look]
        s["recent_looks"] = ([look] + old)[:self.RECENT_LOOKS]
        self.config.save_soon()

    def light_from_colors(self, colors: list[str], what: str = "Colors from a picture") -> int:
        """Spread the colors of a picture over the lights that are on, left to right as they stand
        on the stage, as one change (how many lights took one). No preset shows after it: it is
        saved as one only if the person says so."""
        from . import palette
        with self.lock:
            lights = [self.devices[i] for i in self.targets() if self.states[i].on]
            everyone = list(self.devices.values())
        spans = stage_spans(everyone, self.config.data.get("show_layout"))
        lights.sort(key=lambda d: d.name.lower())   # (lights that share a place divide it in this order)
        patches = palette.spread(colors, [(d.id, d.pixel_count, spans[d.id]) for d in lights])
        with self.saying(what):
            self._apply(patches, preset="")
        return len(patches)

    def light_from_wallpaper(self):
        """The desktop wallpaper's colors on the lights (Undo like a preset): the colors and a small
        picture of it for the window. The hotkey and the window both come here."""
        colors, img = wallpaper_look.look()
        self.remember("Colors from your wallpaper")
        with self.saying("Colors from your wallpaper"):
            done = self.light_from_colors(colors)
        if not done:
            raise ValueError("Switch a light on first, then try again")
        return colors, img

    def step_preset(self, step: int) -> None:
        """The next (+1) or previous (-1) preset in the list's order, from the one that's on, round
        the corner at the ends. With none on, next is the first and previous the last."""
        names = self.preset_names()
        if not names:
            return
        now = self.config["settings"].get("active_preset", "")
        at = names.index(now) + step if now in names else (0 if step > 0 else -1)
        self.remember(f"Preset {names[at % len(names)]}")
        self.apply_preset(names[at % len(names)])

    def save_preset(self, name: str, ids: list[str] | None = None) -> None:
        """Save the lights as they are now. ids = only those lights (None = every visible light; an
        existing preset that holds only some lights keeps its own set)."""
        name = name.strip()
        if not name:
            raise ValueError("Give the preset a name")
        with self.lock:
            visible = self.visible_ids()
            presets = list(self.config["presets"])
            at = next((k for k, p in enumerate(presets) if p["name"] == name), None)
            if ids is None:
                old = presets[at].get("states") if at is not None else None
                ids = [i for i in visible if i in old] if old else visible
                ids = ids or visible        # (all of its lights are gone: start again with every light)
            else:
                ids = list(dict.fromkeys(ids))
                if not ids:
                    raise ValueError("Choose at least one light")
                if any(i not in visible for i in ids):
                    raise ValueError("One of those lights is gone")
                ids = [i for i in visible if i in ids]
            states = {i: self.states[i].to_dict() for i in ids}
            before = self._before_preset(name)
            new = {"name": name, "states": states}
            if at is None:
                presets.append(new)
            else:
                presets[at] = new           # (saved over: it keeps its place, and its hotkey)
            self.config.data["presets"] = presets
            self.config["settings"]["active_preset"] = name
            self._keep_preset(before)
        self.config.save_soon()
        self._changed()

    def rename_preset(self, old: str, new: str) -> None:
        """A preset's new name, everywhere it's used: schedules, apps, automatic looks."""
        new = new.strip()
        names = self.preset_names()
        if not new:
            raise ValueError("Give the preset a name")
        if old not in names:
            raise ValueError("There's no such preset")
        if new != old and new in names:
            raise ValueError(f"There's already a preset called {new}")
        hotkeys.rename_preset_key(self.config["settings"], old, new)
        self.cycle.rename(old, new)     # (before the settings change: it accepts both names for a moment)
        self.focus.rename(old, new)
        self.nanotouch.rename_preset(old, new)
        self.automations.rename(old, new)
        with self.lock:
            self._preset_step = None        # (what it was about may be called something else now)
            self._rename_held(old, new)
            for p in self.config["presets"]:
                if p["name"] == old:
                    p["name"] = new
            s = self.config["settings"]
            if s.get("active_preset") == old:
                s["active_preset"] = new
            s["recent_presets"] = [new if n == old else n for n in (s.get("recent_presets") or [])]
            for key in ("auto_game", "auto_video", "auto_call", "auto_live"):
                if s.get(key) == f"preset:{old}":
                    s[key] = f"preset:{new}"
            s["obs_scenes"] = {k: (f"preset:{new}" if v == f"preset:{old}" else v) for k, v in (s.get("obs_scenes") or {}).items()}
            for item in [*(self.config.data.get("schedules") or []), *(self.config.data.get("app_looks") or [])]:
                if item.get("action") == f"preset:{old}":
                    item["action"] = f"preset:{new}"
                if item.get("then") == old:         # (a wake-up that ends on this preset)
                    item["then"] = new
        self.config.save_soon()
        self._changed()

    def _rename_held(self, old: str, new: str) -> None:
        """The places that keep a preset's name to show it again later follow its rename: Undo and
        Redo, "Someone's home", the breathing exercise, the countdown, the wake-up and the wallpaper
        (or they would put back a preset that is not there any more). Called with the lock held."""
        swap = lambda name: new if name == old else name
        self._steps = [st._replace(preset=swap(st.preset)) for st in self._steps]
        self._redo = [(looks, swap(preset), st._replace(preset=swap(st.preset))) for looks, preset, st in self._redo]
        s = self.config["settings"]
        before = s.get("presence_before")
        if isinstance(before, dict) and before.get("preset") == old:
            s["presence_before"] = {**before, "preset": new}
        for part in (self.breathe, self.newyear, self.wake, self.wallpaper):
            if getattr(part, "_preset", None) == old:
                part._preset = new
        if self.wake.then == old:       # (a sunrise under way that ends on this preset)
            self.wake.then = new

    def move_preset(self, name: str, step: int) -> None:
        """A preset earlier (-1) or later (+1) in the list: the tray, Home and hotkeys 1-9 follow it."""
        with self.lock:
            presets = list(self.config["presets"])
            at = next((k for k, p in enumerate(presets) if p["name"] == name), None)
            if at is None:
                raise ValueError("There's no such preset")
            to = max(0, min(len(presets) - 1, at + int(step)))
            presets.insert(to, presets.pop(at))
            self.config.data["presets"] = presets
        self.config.save_soon()
        self._changed()

    def duplicate_preset(self, name: str) -> str:
        """A copy of a preset right after it ("Cozy copy", "Cozy copy 2", ...), to change without
        losing the original. The copy's name."""
        with self.lock:
            presets = list(self.config["presets"])
            at = next((k for k, p in enumerate(presets) if p["name"] == name), None)
            if at is None:
                raise ValueError("There's no such preset")
            names = {p["name"] for p in presets}
            new, n = f"{name} copy", 2
            while new in names:
                new, n = f"{name} copy {n}", n + 1
            presets.insert(at + 1, {**copy.deepcopy(presets[at]), "name": new})
            self.config.data["presets"] = presets
        self.config.save_soon()
        self._changed()
        return new

    # ---- presets as a code (presetcode.py) ---------------------------------------------------

    def _lights_by_place(self) -> dict[str, list[str]]:
        """The visible lights of each group ("pc", "room"), left to right as they stand on the stage
        (lights that share a place keep name order, like "From a picture")."""
        with self.lock:
            everyone = list(self.devices.values())
            visible = set(self.visible_ids())
        spans = stage_spans(everyone, self.config.data.get("show_layout"))
        out: dict[str, list[str]] = {"pc": [], "room": []}
        for d in sorted((d for d in everyone if d.id in visible), key=lambda d: (d.name.lower(), d.id)):
            out["pc" if d.group == "pc" else "room"].append(d.id)
        for ids in out.values():
            ids.sort(key=lambda i: (spans[i][0] + spans[i][1]) / 2)     # (stable: ties stay in name order)
        return out

    def preset_code(self, name: str) -> str:
        """A preset as a text code to share: its looks per group, no light named."""
        preset = next((p for p in self.config["presets"] if p["name"] == name), None)
        if not preset:
            raise ValueError("There's no such preset")
        lights = self._lights_by_place()
        groups: dict[str, list[dict]] = {}
        for key, ids in lights.items():
            if "states" in preset:
                groups[key] = [preset["states"][i] for i in ids if i in preset["states"]]
            else:       # (a built-in preset: one look for the group)
                look = preset.get(key) or preset.get("all")
                groups[key] = [look] if look and ids else []
        if not any(groups.values()):
            raise ValueError("That preset has no light that's still here to share")
        return presetcode.encode(name, groups)

    def unique_preset_name(self, name: str, taken=()) -> str:
        """A name no preset has yet ("Relax", then "Relax 2", "Relax 3"), also not one of `taken` (names
        about to be added)."""
        return self._unique_preset_name(name, taken)

    def _unique_preset_name(self, name: str, taken=()) -> str:
        names = set(self.preset_names()) | set(taken)
        if name not in names:
            return name
        n = 2
        while True:
            suffix = f" {n}"
            if (new := name[:presetcode.NAME_LENGTH - len(suffix)].rstrip() + suffix) not in names:
                return new
            n += 1

    def preview_preset_code(self, code: str) -> dict:
        """What a code would do here: its name (made unique), each group's runs to draw, and how many
        of this PC's lights it would set. Nothing is changed."""
        read = presetcode.decode(code)
        lights = self._lights_by_place()
        placed = presetcode.place(read["groups"], lights)
        return {"name": self._unique_preset_name(read["name"]),
                "groups": {k: [{"w": r["w"], "off": r["off"], "mode": r["mode"], "color": r["color"],
                                "color2": r["color2"], "effect": r["effect"]} for r in runs]
                           for k, runs in read["groups"].items()},
                "lights": len(placed), "of": sum(len(v) for v in lights.values()),
                "fallback": sum(1 for runs in read["groups"].values() for r in runs if not r["known"])}

    def add_preset_from_code(self, code: str, name: str | None = None) -> str:
        """A preset from a code, on this PC's lights (a preset for some lights when the code has no
        look for a group). The name it got."""
        read = presetcode.decode(code)
        placed = presetcode.place(read["groups"], self._lights_by_place())
        if not placed:
            raise ValueError("That preset has nothing for the lights you have here")
        name = presetcode.clean_name(name) if name is not None and name.strip() else self._unique_preset_name(read["name"])
        if not name:                    # (a name of only invisible characters is no name)
            raise ValueError("Give the preset a name")
        if name in self.preset_names():
            raise ValueError(f"There's already a preset called {name}")
        with self.lock:
            order = self.visible_ids()
            states = {i: placed[i] for i in order if i in placed}
            self.config.data["presets"] = [*self.config["presets"], {"name": name, "states": states}]
        self.config.save_soon()
        self._changed()
        return name

    def add_scene_presets(self, items: list[tuple[str, dict]]) -> list[str]:
        """Presets that set only the lights they name (Presets → Import Hue scenes): `items` are (name,
        {light id: look}). A name a preset has already gets " 2", " 3" (nothing is ever saved over). A light
        that is gone or hidden by now is left out; a preset with none left isn't made. The names it got."""
        added: list[str] = []
        with self.lock:
            visible = set(self.visible_ids())
            presets = list(self.config["presets"])
            for name, looks in items:
                states = {i: look for i, look in looks.items() if i in visible}
                if not states:
                    continue
                order = [i for i in self.visible_ids() if i in states]
                final = self._unique_preset_name(presetcode.clean_name(name) or "Hue scene", added)
                presets.append({"name": final, "states": {i: states[i] for i in order}})
                added.append(final)
            if added:
                self.config.data["presets"] = presets
        if added:
            self.config.save_soon()
            self._changed()
        return added

    def delete_preset(self, name: str) -> None:
        before = self._before_preset(name)
        self.config.data["presets"] = [p for p in self.config["presets"] if p["name"] != name]
        self.cycle.forget(name)
        self.focus.forget(name)
        self.nanotouch.forget_preset(name)
        hotkeys.forget_preset_key(self.config["settings"], name)
        s = self.config["settings"]
        s["recent_presets"] = [n for n in (s.get("recent_presets") or []) if n != name]
        self._keep_preset(before)
        self.config.save_soon()
        self._changed()

    # ---- what uses a preset or a group (the delete windows say it) -------------------------------

    def schedule_does_nothing(self, s: dict) -> str:
        """"preset" or "group" when a schedule entry can't do anything because that is gone, else "".
        (A wake-up whose "then" preset is gone still works: it ends in warm white.)"""
        action, lights = str(s.get("action", "")), str(s.get("lights", "all"))
        if action.startswith("preset:"):
            return "" if action[7:] in self.preset_names() else "preset"
        if action in ("on", "off") and lights.startswith("group:"):
            return "" if self.find_group(lights[6:]) is not None else "group"
        return ""

    def _live_schedules(self, today: datetime.date):
        """The entries that can still run: switched on, and not for a date that is over."""
        for s in list(self.config.data.get("schedules") or []):
            if not isinstance(s, dict) or not s.get("enabled", True):
                continue
            date = str(s.get("date") or "")
            if schedule_dates.once_day(date) and (s.get("ran") or date < today.isoformat()):
                continue
            yield s

    @staticmethod
    def _schedule_words(s: dict) -> str:
        """An entry's time in words: "07:00 on weekdays", "30 min before sunset every day"."""
        time_ = str(s.get("time", ""))
        if time_ in ("sunrise", "sunset"):
            off = s.get("offset") if isinstance(s.get("offset"), int) else 0
            time_ = f"{abs(off)} min {'before' if off < 0 else 'after'} {time_}" if off else f"at {time_}"
            time_ = time_[0].upper() + time_[1:]
        date = str(s.get("date") or "")
        if date:
            try:
                parts = [int(p) for p in date.split("-")]
                day = f"{parts[-1]} {datetime.date(2000, parts[-2], 1):%b}"
                return f"{time_} on {day} {parts[0]}" if len(parts) == 3 else f"{time_} on {day} every year"
            except (ValueError, IndexError):
                return time_
        days = sorted(d for d in s.get("days", range(7)) if d in range(7))
        named = {(0, 1, 2, 3, 4, 5, 6): "every day", (0, 1, 2, 3, 4): "on weekdays", (5, 6): "at weekends"}.get(tuple(days))
        if named:
            return f"{time_} {named}"
        short = [("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[d] for d in days]
        return f"{time_} on {', '.join(short[:-1]) + ' and ' if len(short) > 1 else ''}{short[-1] if short else ''}".rstrip()

    @staticmethod
    def _used(nothing: list[str], others: list[tuple[str, str]]) -> dict:
        """{"uses": [phrases], "after": what happens to them}. nothing: the ones that will do nothing;
        others: (phrase, sentence) for the ones where something else happens."""
        special = list(dict.fromkeys(sentence for _, sentence in others))
        if nothing:
            who = "The rest" if special else "That" if len(nothing) == 1 else "Those"
            special.append(f"{who} will do nothing without it.")
        return {"uses": nothing + [phrase for phrase, _ in others], "after": " ".join(special)}

    def preset_uses(self, name: str, now: datetime.datetime | None = None) -> dict:
        """Where a preset is chosen, in the words the window uses, and what happens there once it is
        deleted (see _used). Only what is switched on. It only reads."""
        s, data = self.config["settings"], self.config.data
        action = f"preset:{name}"
        times = list(self._live_schedules((now or datetime.datetime.now()).date()))
        nothing = [self._schedule_words(e) for e in times if e.get("action") == action]
        obs_on = bool(self.obs.settings.get("on"))
        nothing += [words for key, words in (("auto_game", "A game is full screen"), ("auto_video", "A video is full screen"),
                                             ("auto_call", "You're in a call"), ("auto_live", "You're on air"))
                    if s.get(key) == action and (key != "auto_live" or obs_on)]
        nothing += [f"{a.get('name') or a.get('exe')} is open" for a in data.get("app_looks") or []
                    if isinstance(a, dict) and a.get("action") == action]
        if obs_on:
            nothing += [f"The OBS scene {scene}" for scene, look in (s.get("obs_scenes") or {}).items() if look == action]
        others = []
        for e in times:
            if str(e.get("action", "")).startswith("wake:") and e.get("then") == name:
                at = self._schedule_words(e)
                at = f"at {at}" if at[:1].isdigit() else at[:1].lower() + at[1:]
                others.append((f"The wake-up {at}", "A wake-up that ends on it will end in warm white."))
        if self.cycle.active and name in self.cycle.names:
            left = len([n for n in self.cycle.names if n != name])
            others.append(("Presets in turn", "Presets in turn will go on without it." if left > 1 else "Presets in turn will stop."))
        last = s.get("focus_last")
        if isinstance(last, dict) and last.get("look") == name:
            others.append(("The focus timer", "The focus timer goes back to Keep my lights."))
        key = hotkeys.keys_from(s, [name]).get(hotkeys.named(name)) if s.get("hotkeys") else ""
        if key:
            others.append((key, "Its hotkey goes with it."))
        gestures = {"tap": "A tap", "double": "A double tap", "up": "A swipe up", "down": "A swipe down",
                    "left": "A swipe left", "right": "A swipe right"}
        for dev_id in list(data.get("nanoleaf_touch") or {}):
            touch = self.nanotouch.settings(dev_id)
            if touch["on"]:
                dev = self.devices.get(dev_id)
                others += [(f"{gestures[g]} on {dev.name if dev else 'a Nanoleaf'}", "Its Nanoleaf touch goes back to Nothing.")
                           for g, a in touch["actions"].items() if a == action]
        return self._used(nothing, others)

    def group_uses(self, name: str, now: datetime.datetime | None = None) -> dict:
        """Where one of your groups is chosen, and what happens there once it is deleted. Like preset_uses."""
        found = self.find_group(name)
        if found is None:
            return self._used([], [])
        s = self.config["settings"]
        same = lambda value: isinstance(value, str) and value.strip().casefold() == found.casefold()
        picks = lambda value: isinstance(value, str) and value.startswith("group:") and same(value[6:])
        nothing = [self._schedule_words(e) for e in self._live_schedules((now or datetime.datetime.now()).date())
                   if e.get("action") in ("on", "off") and picks(e.get("lights"))]
        everything, others = [], []
        if s.get("attention") and picks(s.get("attention_lights")):
            everything.append("A program wants your attention")
        alerts = s.get("sound_alerts") if isinstance(s.get("sound_alerts"), dict) else {}
        if alerts.get("on"):
            if picks(alerts.get("lights")):
                everything.append("Doorbell and other sounds")
            elif any(isinstance(k, dict) and picks(k.get("lights")) for k in (alerts.get("kinds") or {}).values()):
                others.append(("A sound with lights of its own", "That sound will use the same lights as the others."))
        breaks = s.get("break_reminders") if isinstance(s.get("break_reminders"), dict) else {}
        if picks(breaks.get("lights")) and any(isinstance(k, dict) and k.get("on") for k in breaks.values()):
            everything.append("Break reminders")
        breathing = s.get("breathe_last")
        if isinstance(breathing, dict) and same(breathing.get("group")):
            everything.append("The breathing exercise")
        if everything:
            words = f"{', '.join(everything[:-1])} and {everything[-1]}" if len(everything) > 1 else everything[0]
            others = [(one, f"{words} will use all lights instead.") for one in everything] + others
        clap = s.get("clap") if isinstance(s.get("clap"), dict) else {}
        if clap.get("on") and picks(clap.get("lights")):
            where = "the room's lights" if "room" in self.groups_present() else "all lights"
            others.append(("Clap twice", f"Clap twice will switch {where} instead."))
        here = s.get("presence") if isinstance(s.get("presence"), dict) else {}
        chosen = here.get("groups") if isinstance(here.get("groups"), list) else []
        if here.get("on") and here.get("lights") == "groups" and any(same(g) for g in chosen):
            left = any(not same(g) and self.find_group(g) is not None for g in chosen)
            others.append(("While you're away", "While you're away will go on with your other groups." if left
                           else "While you're away will have no lights to play with."))
        return self._used(nothing, others)

    # ---- a preset you saved over or deleted, back as it was --------------------------------------

    _WITH_PRESET = ("settings", "nanoleaf_touch")      # where a preset's name is used besides the list: its key, the last choices, touch

    def _before_preset(self, name: str) -> dict | None:
        """A preset as it is now, just before it is saved over or deleted (None: there is none)."""
        with self.lock:
            data = self.config.data
            at = next((k for k, p in enumerate(data["presets"]) if p["name"] == name), None)
            if at is None:
                return None
            return {"at": at, "preset": copy.deepcopy(data["presets"][at]),
                    "around": {part: copy.deepcopy(data.get(part) or {}) for part in self._WITH_PRESET}}

    def _keep_preset(self, before: dict | None) -> None:
        """After it: keep the preset, and what changed around it, for undo_preset. The last one only, in memory only.
        (A new preset has nothing to go back to: an older step stays.)"""
        if before is None:
            return
        with self.lock:
            changed = []
            for part, old in before.pop("around").items():
                now = self.config.data.get(part) or {}
                changed += [(part, k, k in old, old.get(k), copy.deepcopy(now.get(k))) for k in {*old, *now} if old.get(k) != now.get(k)]
            name = before["preset"]["name"]
            self._preset_step = {**before, "changed": changed, "deleted": all(p["name"] != name for p in self.config["presets"])}

    def undo_preset(self) -> str:
        """The preset you saved over or deleted last, back in its place with its look, its key and where else it was
        chosen (what you changed there since stays). Your lights don't change. Its name."""
        with self.lock:
            step, self._preset_step = self._preset_step, None
            if step is None:
                raise ValueError("There's no preset to bring back")
            preset, presets = step["preset"], list(self.config["presets"])
            name = preset["name"]
            at = next((k for k, p in enumerate(presets) if p["name"] == name), None)
            if step["deleted"]:
                if at is not None:
                    raise ValueError(f"There's already a preset called {name}")
                presets.insert(min(step["at"], len(presets)), preset)
            else:
                if at is None:
                    raise ValueError("There's no such preset")
                presets[at] = preset
            self.config.data["presets"] = presets
            for part, key, had, old, became in step["changed"]:
                table = self.config.data.get(part)
                if key == "active_preset" or not isinstance(table, dict) or table.get(key) != became:
                    continue
                if had:
                    table[key] = old
                else:
                    table.pop(key, None)
            s = self.config["settings"]
            if not step["deleted"] and s.get("active_preset") == name:
                s["active_preset"] = ""         # (the lights show what was saved over it, not this)
        self.config.save_soon()
        self._changed()
        return name

    # ---- snapshot for the UI ---------------------------------------------------------------

    def snapshot(self) -> dict:
        hidden = set(self.config["hidden"])
        with self.lock:
            devices = []
            for dev_id, dev in self.devices.items():
                d = dev.describe()
                d["state"] = self.states[dev_id].to_dict()
                d["hidden"] = dev_id in hidden
                d["balance"] = self.balance(dev_id)
                if d.get("kind") == "nanoleaf":
                    d["touch"] = self.nanotouch.describe(dev_id)
                d["keys"] = paintkeys.has_keys(dev)      # (a keyboard whose keys Glowstage knows: My keyboard, paintkeys.py)
                trouble = self.drops.trouble(dev_id)     # (a light that keeps dropping off: Home says so, with advice; drops.py)
                if trouble:
                    d["drops"] = trouble
                devices.append(d)
        devices.sort(key=lambda d: (d["group"] != "pc", d["name"].lower()))
        return {
            "revision": self.revision,
            "devices": devices,
            "presets": self.preset_previews(),
            "touchChoices": [list(c) for c in NANO_CHOICES],
            "groups": self.groups_info(),
            "activePreset": self.config["settings"].get("active_preset", ""),
            "showExcluded": list(self.config.data.get("show_excluded") or []),
            "locked": sorted(self.locked_ids() & set(self.devices)),
            "schedules": list(self.config.data.get("schedules") or []),
            "appLooks": list(self.config.data.get("app_looks") or []),
            "effects": [e.describe() for e in EFFECTS.values()],
            "hubs": [h.describe() for h in list(self.hubs.values())],
            "drivers": [d.describe() for d in drivers().values()],
            "stage": self.stage(),
            **self.live_status(),
        }

    def live_status(self) -> dict:
        """The parts of the snapshot that change without a new revision: what the show hears and
        does, the sound output, and the downloads in progress. The window gets these every second,
        the rest only when the revision changed."""
        return {
            "revision": self.revision,
            "openrgb": self.openrgb.describe(),
            "razer": self.razer.describe(),
            "steelseries": self.steelseries.describe(),
            "genreAi": {**genre_install.describe(), "active": self.engine.show.genre.model_name},
            "audio": {"device": self.engine.audio.device, "listening": self.engine.audio.active,
                      "kind": self.engine.audio.device_kind, "sync": self.show_sync(),
                      "source": self.engine.audio.source, "missing": self.engine.audio.missing,
                      "app": getattr(self.engine.audio, "app_info", lambda: None)(),    # (one program: its name and whether it is heard)
                      "appsOk": getattr(self.engine.audio, "apps", None) is not None and self.engine.audio.apps.available()},
            "show": self.engine.show.info() if self.engine.show_active else None,
            "auto": self.automations.active,
            "autoPaused": self.automations.paused_until(),
            "games": self.games.describe(),
            "obs": self.obs.describe(),
            "mqtt": self.mqtt.describe(),
        }

    # ---- stage layout (where each light sits for the light show) ------------------------------

    def stage(self) -> dict:
        overrides = self.config.data.get("show_layout") or {}
        with self.lock:
            devices = list(self.devices.values())
        return {dev_id: {"start": a, "end": b, "layer": layer, "custom": dev_id in overrides}
                for dev_id, (a, b, layer) in stage_spans(devices, overrides).items()}

    def set_stage(self, dev_id: str, span) -> None:
        """Place a light on the stage: [start, end, "front"|"back"] (0 = left, 1 = right; start >
        end runs it the other way), or None to put it back where Glowstage would put it."""
        layout = self.config.data.setdefault("show_layout", {})
        if span is None:
            layout.pop(dev_id, None)
        else:
            a, b = (round(min(1.0, max(0.0, float(v))), 3) for v in span[:2])
            layer = span[2] if len(span) > 2 and span[2] in ("front", "back") else "front"
            if abs(a - b) < 0.02:
                raise ValueError("A light needs some width on the stage")
            layout[dev_id] = [a, b, layer]
        self.config.save_soon()
        self._changed()

    def set_show_excluded(self, ids) -> None:
        """The lights that sit the light show out (keep their own look when it starts)."""
        self.config.data["show_excluded"] = sorted({str(i) for i in (ids or [])})
        self.config.save_soon()
        self._changed()

    def reset_stage(self) -> None:
        self.config.data["show_layout"] = {}
        self.config.save_soon()
        self._changed()

    # ---- sync: when you hear the sound, per sound output --------------------------------------

    def show_sync(self) -> dict:
        """How long the music lights wait for the sound to reach your ears (ms; below 0 they run
        further ahead instead), for the sound output in use: what was set for it, else a guess
        from how it is connected. Bluetooth plays the sound ~0.2 s after the PC sends it."""
        audio = self.engine.audio
        saved = self.config.data.get("show_sync") or {}
        if audio.source and not apploopback.parse_source(audio.source):    # a microphone hears the music right away: 0 ms unless set for this microphone
            name = audio.device if audio.device_kind == "microphone" else ""
            if name and name in saved:
                return {"ms": int(saved[name]), "auto": False}
            return {"ms": 0, "auto": True}
        if audio.device and audio.device in saved:
            return {"ms": int(saved[audio.device]), "auto": False}
        if audio.device_kind == "bluetooth":
            return {"ms": BLUETOOTH_SYNC_MS, "auto": True}
        return {"ms": int(saved.get("", 0)), "auto": "" not in saved}

    def set_show_sync(self, ms) -> None:
        """Set the sync for the sound output in use (or, before anything was heard, for every
        output that has none of its own); None goes back to the automatic guess."""
        saved = self.config.data.setdefault("show_sync", {})
        audio = self.engine.audio
        key = audio.device or ""
        if audio.source and not apploopback.parse_source(audio.source) and (not key or audio.device_kind != "microphone"):
            raise ValueError("Glowstage doesn't know the microphone's name yet: start the show once")
        if ms is None:
            saved.pop(key, None)
        else:
            saved[key] = int(round(min(SYNC_MAX_MS, max(SYNC_MIN_MS, float(ms))) / 5) * 5)
        self.config.save_soon()
        self._changed()

    # ---- what the light show listens to: the PC's sound (default) or a microphone -----------------

    def show_inputs(self) -> dict:
        """The PC's microphones, Windows' default marked, the programs that have sound open (and the one
        chosen before), and what is chosen now ("" = the PC's sound)."""
        audio = self.engine.audio
        found = audio.microphones()
        inputs = [{"id": m["id"], "name": m["name"], "default": m["id"] == found["default"]} for m in found["inputs"]]
        ok = audio.apps.available()
        return {"inputs": inputs, "input": audio.source, "appsOk": ok,
                "apps": audio.apps.choices(audio.source) if ok else []}

    def set_show_input(self, value) -> None:
        """Listen to "" (what the PC plays), "default" (Windows' default microphone), a microphone's id
        or "app:<exe>" (one program). Nothing opens until the show or a music look needs the sound."""
        asked = str(value or "").strip()
        value = clean_source(value)
        name = ""
        exe = apploopback.parse_source(value)
        if asked.lower().startswith(apploopback.PREFIX) and not exe:
            raise ValueError("Choose a program from the list")
        if exe:
            if not self.engine.audio.apps.available():
                raise ValueError("This Windows can't listen to one program (it needs Windows 11)")
            name = self.engine.audio.apps.name(exe)
        elif value:
            found = self.engine.audio.microphones()
            names = {m["id"]: m["name"] for m in found["inputs"]}
            wanted = found["default"] if value == DEFAULT_MIC else value
            if value != DEFAULT_MIC and wanted not in names:
                raise ValueError("That microphone isn't there")
            name = names.get(wanted, "")
        self.config["settings"]["show_input"] = value
        self.engine.audio.set_source(value, name)
        self.config.save_soon()
        self._changed()

    def set_dmx_fixtures(self, hub_id: str, fixtures: list[dict]) -> None:
        """Patch the fixtures of a DMX universe (from the DMX editor)."""
        hub = self.hubs.get(hub_id)
        if hub is None or hub.kind != "dmx":
            raise ValueError("Not a DMX universe")
        fixtures = dmx.clean_fixtures(fixtures)      # (checked first: the lights of this universe are only replaced by ones that can exist)
        self.config["devices"][hub_id]["fixtures"] = fixtures
        hub.entry["fixtures"] = fixtures
        with self.lock:
            for old in list(hub.devices):
                self.devices.pop(old, None)
                self.drops.forget(old)
                worker = self.workers.pop(old, None)
                if worker is not None:
                    worker.stop()
        for dev in hub.set_fixtures(fixtures).values():
            self._register(dev)
            self._connect_async(dev)
        self.config.save_soon()
        self._changed()
