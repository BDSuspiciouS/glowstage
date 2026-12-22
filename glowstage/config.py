"""Persistent settings, devices, last states and presets in %APPDATA%\\Glowstage\\config.json."""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from pathlib import Path

from . import backups, obs
from .paths import APP_DIR

log = logging.getLogger(__name__)

CONFIG_PATH = APP_DIR / "config.json"

# A preset sets every light the same ("all"), the PC's lights and the room's lights each their own
# way ("pc", "room", falling back to "all"), or each light as it was saved ("states": id -> state).
DEFAULT_PRESETS = [
    {"name": "Rainbow", "all": {"on": True, "brightness": 100, "mode": "effect", "effect": "rainbow", "speed": 40}},
    {"name": "Warm white", "all": {"on": True, "brightness": 70, "mode": "color", "color": "#ffb46b"}},
    {"name": "Follow the sun", "room": {"on": True, "brightness": 100, "mode": "effect", "effect": "daylight"},
                               "pc": {"on": True, "brightness": 35, "mode": "effect", "effect": "daylight"}},
    {"name": "Focus", "room": {"on": True, "brightness": 95, "mode": "color", "color": "#eaf1ff"},
                      "pc": {"on": True, "brightness": 30, "mode": "color", "color": "#eaf1ff"}},
    {"name": "Reading", "room": {"on": True, "brightness": 90, "mode": "color", "color": "#ffdcb0"},
                        "pc": {"on": True, "brightness": 12, "mode": "color", "color": "#ffb46b"}},
    {"name": "Cozy", "room": {"on": True, "brightness": 45, "mode": "color", "color": "#ff8f3f"},
                     "pc": {"on": True, "brightness": 35, "mode": "effect", "effect": "breathing",
                            "color": "#ff6a1a", "speed": 12}},
    {"name": "Gaming", "pc": {"on": True, "brightness": 100, "mode": "effect", "effect": "rainbow", "speed": 55},
                       "room": {"on": True, "brightness": 55, "mode": "effect", "effect": "wave",
                                "color": "#3a00ff", "color2": "#00d0ff", "speed": 30}},
    {"name": "Chill", "all": {"on": True, "brightness": 60, "mode": "effect", "effect": "wave",
                              "color": "#5b2bff", "color2": "#00b8ff", "speed": 22}},
    {"name": "Cyberpunk", "all": {"on": True, "brightness": 100, "mode": "effect", "effect": "wave",
                                  "color": "#ff0090", "color2": "#00f0ff", "speed": 45}},
    {"name": "Movie", "pc": {"on": True, "brightness": 70, "mode": "effect", "effect": "screen"},
                      "room": {"on": True, "brightness": 35, "mode": "effect", "effect": "screen"}},
    {"name": "Late night", "all": {"on": True, "brightness": 45, "mode": "effect", "effect": "wave",
                                   "color": "#2a3cff", "color2": "#8a2cff", "speed": 15}},
    {"name": "Festival", "all": {"on": True, "brightness": 100, "mode": "effect", "effect": "music_show",
                                 "speed": 70}},
    {"name": "Party", "all": {"on": True, "brightness": 100, "mode": "effect", "effect": "music_party",
                              "speed": 60}},
    {"name": "Club", "all": {"on": True, "brightness": 100, "mode": "effect", "effect": "music_ripple",
                             "speed": 55}},
    {"name": "Slow jam", "all": {"on": True, "brightness": 70, "mode": "effect", "effect": "music_romantic",
                                 "color": "#0a1aff", "color2": "#b0002e", "speed": 35}},
]

# Built-in presets as earlier versions had them: a preset still exactly like this is replaced by
# its new version on upgrade (one the user changed or saved over is left alone).
OLD_PRESETS = {
    "Focus": {"name": "Focus", "all": {"on": True, "brightness": 90, "mode": "color", "color": "#eaf1ff"}},
    "Movie": {"name": "Movie", "all": {"on": True, "brightness": 70, "mode": "effect", "effect": "screen"}},
}
PRESETS_VERSION = 3


SHIPPED_NAMES = frozenset(d["name"] for d in DEFAULT_PRESETS)
_SHIPPED_LOOKS = [{k: v for k, v in p.items() if k != "name"} for p in (*DEFAULT_PRESETS, *OLD_PRESETS.values())]


def preset_is_yours(preset: dict) -> bool:
    """Whether a preset is one you made or changed (the Presets page lists those first). Every way of
    making or changing one in the app keeps each light's own look ("states"), which no built-in preset
    has: so a built-in name without it is the app's, also in the form an older version shipped. A built-in
    look under a name of your own is one you copied or renamed. Anything else without "states" wasn't made in
    the app (it was put in the settings file): it stays between the looks of its kind."""
    if "states" in preset:
        return True
    return preset.get("name") not in SHIPPED_NAMES and {k: v for k, v in preset.items() if k != "name"} in _SHIPPED_LOOKS


def upgrade_presets(presets: list[dict]) -> list[dict]:
    """Bring the built-in presets of an older install up to date: untouched old ones become their
    new version, new ones are added after the built-in one before them; the user's own stay."""
    out = [copy.deepcopy(next((d for d in DEFAULT_PRESETS if d["name"] == p.get("name")), p))
           if OLD_PRESETS.get(p.get("name")) == p else p for p in presets]
    names = {p.get("name") for p in out}
    for i, d in enumerate(DEFAULT_PRESETS):
        if d["name"] in names:
            continue
        before = next((j for j, p in enumerate(out) if i and p.get("name") == DEFAULT_PRESETS[i - 1]["name"]), None)
        out.insert(0 if i == 0 else len(out) if before is None else before + 1, copy.deepcopy(d))
        names.add(d["name"])
    return out


DEFAULTS = {
    "version": 1,
    "devices": {},      # network lights: id -> {kind, host, port, token}
    "names": {},        # custom display names: id -> name
    "hidden": [],       # device ids hidden from the UI
    "groups": [],       # your own groups of lights: [{"name": "Desk", "ids": [...]}], 12 at most (a light that is gone stays in them)
    "balance": {},      # id -> {"warmth": -50..50, "max": 20..100}: a light's white balance and what full brightness means for it
    "states": {},       # id -> LightState dict (restored on launch)
    "presets": DEFAULT_PRESETS,
    "openrgb": {"auto_launch": True, "elevated": False, "path": "", "port": 6742, "zone_sizes": {}},
    "razer": {"on": False, "types": ["keyboard", "mouse", "mousepad"]},   # Razer devices through Synapse (devices/razer_chroma.py): the switch and which device types you have
    "steelseries": {"on": False, "types": ["keyboard", "mouse"]},   # SteelSeries GG's GameSense (devices/steelseries.py): off until switched on; the device types to light (keyboard, mouse, headset)
    "show_layout": {},  # id -> [start, end, "front"|"back"]: where a light sits on the stage
    "show_sync": {},      # sound output name -> ms the music lights wait for the sound ("" = any output)
    "show_excluded": [],  # ids of lights that keep their own look while the light show runs
    "locked": [],         # ids of lights Glowstage leaves alone: they change only when you change them yourself (manager.py)
    "nanoleaf_touch": {},   # id of a Nanoleaf -> {"on": bool, "actions": {"tap"|"double"|"up"|"down"|"left"|"right": "none"|"lights"|"show"|"brighter"|"darker"|"next_preset"|"busy"|"countdown"|"preset:<name>"}} (nanotouch.py)
    "online": {},         # what online.py last heard from GitHub (latest version, support links)
    "schedules": [],      # [{"time": "23:00" | "sunrise" | "sunset", "offset": minutes (-180..180, sun times only),
                          #   "days": [0..6] (Monday = 0), "action": "off" | "on" | "show" | "preset:<name>" | "wake:15|30|45" | "sleep:15|30|45|60", "enabled": true,
                          #   optional "lights" for "on" and "off": "all" (default) | "pc" | "room" | "group:<name>",
                          #   optional "over" for "preset:<name>": 0 (now, default) | 5 | 15 | 30 | 60 minutes to glide into it (glide.py),
                          #   optional "then" for "wake:<n>": the preset name the lights glide into after the wake-up (glide.py),
                          #   optional "leeway": 5 | 15 | 30 | 60, minutes the entry may run later than its time, a minute picked per day (manager.schedule_shift),
                          #   optional "date": "12-24" (every year) | "2026-12-24" (once, then "ran": "2026-12-24") instead of the weekdays: schedule_dates.py}]
    "games": {"cs2": False, "lol": False, "dota": False, "rl": False, "elite": False, "port": 0, "token": "",   # game lighting (games.py): CS2, Dota 2 and Rocket League connected, League switched on, where CS2 and Dota send to
              "rl_port": 49123, "rl_original": None,
              "wt": {"on": False, "port": 8111, "name": ""},   # War Thunder (warthunder.py): the switch, the port its own server answers on, and your in-game name (for your kills and losses)
              "racing": {"on": False, "forza_port": 5300, "f1_port": 20777, "outgauge_port": 4444, "gt7_address": ""}},   # racing games (racing.py): the switch and the three UDP ports the games send to (Forza; F1 and DiRT; BeamNG and Live for Speed) and the address of a PlayStation with Gran Turismo 7 ("" = off; a private address only). Elite Dangerous: follow its own files while it runs (nothing to set up). Rocket League's Stats API: the port its ini names, and what PacketSendRate and Port held before we switched it on (put back when disconnecting)
    "remote": {"on": False, "port": 0, "token": ""},   # the phone remote (remote.py)
    "mqtt": {"on": False, "host": "", "port": 1883, "user": "", "password": "", "tls": False, "base": "", "known": []},   # your lights in Home Assistant through an MQTT broker (mqtt.py): the password is kept protected by Windows, never as text; "known" are the discovery topics we published (so they can be cleared)
    "obs": {"on": False, "port": 4455, "password": "", "when": "both"},   # OBS Studio (obs.py): "when" is stream, record or both; the password is kept protected by Windows, never as text
    "app_looks": [],      # [{"exe": "photoshop.exe", "name": "Adobe Photoshop", "action": "preset:Focus"}]: while open
    "settings": {"close_to_tray": True, "start_minimized": False, "restore_on_launch": True,
                 "lights_on_at_startup": True, "pc_lights_off_at_shutdown": True,
                 "room_lights_off_at_shutdown": True, "show_strobe": True,
                 "show_calmer_night": True,   # the light show is softer and gentler in quiet hours (showcalm.py); does nothing while quiet hours are off
                 "show_colors": [],      # the light show in your own colors: 2-5 as #rrggbb, [] = the colors follow the music
                 "show_colors_source": "music",   # where the show's colors come from: "music", "mine" (show_colors) or "album" (the cover of what's playing: albumcolors.py). A config without it goes by show_colors, as before
                 "show_input": "",       # what the light show listens to: "" = what the PC plays, "default" = Windows' default microphone, or a microphone's id (audio.py)
                 "soft_flashes": False,  # no light jumps: every look brightens and dims softly (soft.py)
                 "colorblind_signals": False,   # signals that tell red from green use orange and blue instead (signals.py)
                 "newyear_countdown": False,   # on New Year's Eve the lights count down from 23:59:50 and burst into fireworks at midnight (newyear.py)
                 "lock_keys": False,     # Caps Lock, Num Lock and Scroll Lock shown on per-key keyboards (lockkeys.py)
                 "lock_keys_which": ["caps", "num", "scroll"],   # ... which of them
                 "lock_keys_color": "",  # ... in what color ("" = white)
                 "signal_keys": False,   # busy, no internet, rain and a low battery shown on keys of a per-key keyboard (signalkeys.py)
                 "signal_keys_busy": "insert",       # ... which key each one has: a key of signalkeys.KEYS, or "" (none)
                 "signal_keys_net": "home",
                 "signal_keys_rain": "pageup",
                 "signal_keys_battery": "pagedown",
                 "mic_mute_key": "",     # a key of a per-key keyboard that turns red while the microphone is muted: "" (none), "scroll", "pause", "esc", "caps" or "num" (micmute.py)
                 "mic_mute_light": "",   # ... and/or a light (its id) that shows it
                 "mic_mute_call": False,  # ... only while a program uses the microphone
                 "mic_mute_color": "",   # ... in what color ("" = red)
                 "net_watch": False,     # one light turns a dim warning color while the PC has no internet (netwatch.py)
                 "net_watch_light": "",  # ... which light (its id)
                 "rain_watch": False,    # one light turns a soft blue while rain is expected within 30 minutes (rainwatch.py)
                 "rain_watch_light": "", # ... which light (its id)
                 "air_watch": False,     # one light takes a soft color while the air outside is poor (airwatch.py)
                 "air_watch_light": "",  # ... which light (its id)
                 "air_watch_from": "poor",   # ... from which band of the European AQI: "moderate", "poor" or "very_poor"
                 "busy_light": "",       # the one light that tells the house you're busy ("" = none: busy is off; busy.py) ...
                 "busy_free": False,     # ... shows a soft green when you say you're free (off: it goes dark)
                 "busy_call": False,     # ... and goes busy by itself while you're on a call (a camera or microphone in use)
                 "volume_keys": False,   # the number keys of a per-key keyboard show the volume for a moment when it changes (volume.py)
                 "volume_color": "",     # ... in what color ("" = white)
                 "timer_keys": False,    # the F-keys of a per-key keyboard show how much of the focus or sleep timer is left (timerkeys.py)
                 "hotkey_keys_glow": False,   # the keys that have a Glowstage hotkey light up on a per-key keyboard while you hold the hotkeys' modifiers (hotkeyglow.py)
                 "game_keys": False,     # W, A, S and D (and the keys you add) glow on a per-key keyboard while a game is on (gamekeys.py)
                 "game_keys_more": [],   # ... which keys to add: "space", "shift", "ctrl", "qerf", "numbers", "arrows"
                 "game_keys_color": "",  # ... in what color ("" = warm white)
                 "attention": False,     # a soft pulse in a program's color when it flashes its taskbar button (attention.py)
                 "attention_lights": "",  # ... on which lights: "" (all), "group:<name>" or "light:<id>"
                 "attention_color": "#ffb000",   # ... the color for a program that has none of its own
                 "attention_glow": False,  # ... and one light keeps a dim glow until you look
                 "attention_glow_light": "",   # ... which light (its id)
                 "attention_full_screen": True,   # ... but not while a game runs full screen
                 "sound_alerts": {"on": False, "mic": "default", "lights": "", "kinds": {}},   # the doorbell, a knock, a smoke alarm, a phone, a baby, a dog, a beep as a pulse of light, heard by a microphone (sound_alerts.py): the switch, the microphone ("default" or its id), which lights ("" = all, "group:<name>", "light:<id>") and per kind {"on", "color", optional "lights" of its own: "all", "group:<name>", "light:<id>"; none = the general choice} (a kind that isn't there has its own defaults)
                 "clap": {"on": False, "lights": "room"},   # two claps switch the lights off when any are on, on when all are off, heard by the microphone of sound alerts (clap.py): the switch and which lights ("room", "all" or "group:<name>")
                 "glide": "smooth",      # how lights change: "instant", "smooth" or "slow" (devices/base.py GLIDES)
                 "white_leds": True,     # a white goes to the white LEDs of lights that have them (Hue, LIFX, WiZ, Govee, Yeelight, Nanoleaf, Shelly RGBW) instead of an RGB mix; off = always RGB (devices/base.py white_for)
                 "theme": "dark",        # the look of the window: "dark", "light" or "system" (like Windows); see winutil.THEMES
                 "ui_zoom": 100,         # the size of text and controls in the window, in percent: 90, 100, 115, 130 or 150 (winutil.UI_ZOOMS)
                 "setup_done": False,    # the welcome tour ran (or was skipped)
                 "active_preset": "",    # the preset the lights show now ("" once changed by hand)
                 "recent_presets": [],   # the presets you used last, newest first (the tray's Presets menu; manager.note_preset_used)
                 "recent_looks": [],     # the looks you picked last, newest first ("Used last" on the Effects tab; manager.note_look_used)
                 "hotkeys": False,       # Ctrl+Alt+Shift+L/S/1-9 from any program (see hotkeys.py)
                 "hotkey_keys": {},      # the keys changed from those defaults: {action: "Ctrl+Alt+L", "" = none}
                 "check_updates": True,  # ask GitHub once a day for a new version and the support links
                 "auto_update": False,   # download new versions quietly and install them when nobody's using the PC (updater.AutoUpdate)
                 "auto_show": False,     # start the light show by itself when music plays (automations.py)
                 "auto_paused_until": 0,  # time.time() until which no automatic look runs (0: none)
                 "night_limit": {"on": False, "from": "23:00", "to": "07:00", "max": 30},   # night.py
                 "quiet_hours": {"on": False, "from": "23:00", "to": "07:00", "baby": True, "scripts": False, "same_as_night": False},   # quiet.py
                 "ok_to_wake": {"on": False, "light": "", "bed": "19:30", "wake": "07:00", "days": [0, 1, 2, 3, 4, 5, 6], "dim": 8, "minutes": 30},   # oktowake.py
                 "break_reminders": {"look": {"on": False, "every": 20}, "stand": {"on": False, "every": 60}, "water": {"on": False, "every": 60}, "lights": ""},   # reminders.py
                 "night_skip_until": 0,  # "Not tonight": no night limit until then (time.time())
                 "presence": {"on": False, "lights": "room", "groups": [], "when": "sunset", "at": "17:30", "off": "23:30"},   # Someone's home while you're away (presence.py)
                 "presence_before": None,   # how those lights looked when it was switched on: {"looks", "preset"}, put back when it's switched off
                 "auto_game": "",        # a game in full screen: "", "screen" or "preset:<name>"
                 "auto_video": "",       # a video in full screen: the same
                 "screen_display": "",   # the display Screen sync follows: "" main, "auto" (where a full-screen window is) or a device name (screen.py)
                 "screen_bars": True,    # Screen sync skips the black bars of a film and takes the picture only (screen.py)
                 "auto_call": "",        # the camera or microphone in use (a call): "" or "preset:<name>"
                 "auto_live": "",        # streaming or recording in OBS (obs.py): "" or "preset:<name>"
                 "obs_scenes": {},       # a look per OBS scene: {scene name: "preset:<name>" or ""}; the scene on the program wins over auto_live
                 "away_lights": "",      # locked, screen off or asleep: "" nothing, "pc" or "all" off (away.py)
                 "idle_dim": 0,          # no key or mouse move for this many minutes (5, 10, 15 or 30; 0 = off): the lights dim (idledim.py)
                 "idle_dim_lights": "pc",   # ... which: "pc" (the PC's lights) or "all"
                 "idle_dim_level": 20,   # ... to this percent of their own brightness (10, 20, 30 or 50)
                 "battery_ease": False,  # a laptop on battery: the PC's lights dim and moving looks hold still (battery.py)
                 "battery_level": 30,    # ... the PC's lights dim to this percent (0 = off, 10, 30 or 50)
                 "battery_pause": True,  # ... and moving looks show as their plain color
                 "battery_low": 0,       # the battery is low below this percent (10, 15 or 20; 0 = no warning): one PC light turns a dim amber
                 "battery_low_light": "",   # ... which light (its id); "" = the first PC light
                 "weather_place": {},    # the town "Weather outside" asks Open-Meteo about: {"name", "lat", "lon"}, {} = the middle of your country (weather.py)
                 "app_color_other": "icon",   # "The app you're in": what a program that isn't in the table gets: "icon" (its icon's color) or "color" (the one below) (appcolor.py)
                 "app_color_pick": "#3a6bff",   # ... the one color you pick
                 "flow": False,         # animations run from light to light along the stage (effects._places)
                 "first_run": "",        # the day Glowstage first ran (YYYY-MM-DD)
                 "support_asked": "",    # "", "later:YYYY-MM-DD", "never" or "done" (the support card)
                 "seen_version": "",     # the version whose "what's new" card was seen (whatsnew.py)
                 "recent_colors": [],    # the last 8 colors set by hand, newest first (#rrggbb)
                 "presets_version": PRESETS_VERSION},
}


READ_TRIES, READ_WAIT = 4, 0.25     # opening config.json: tries, and seconds between them


def _merge(defaults: dict, data: dict) -> dict:
    out = copy.deepcopy(defaults)
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("devices", "names", "states"):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.lock = threading.RLock()
        self._timer: threading.Timer | None = None
        self._save_failures = 0     # saves that failed in a row (the wait before the next try grows)
        self.watchers: list = []   # called (no arguments) at every change that is saved: parts that sleep until a setting may have changed (automations.py)
        self.recovered = ""     # the day of the copy brought back for a config.json that couldn't be read
        self.closed = False     # replaced by a copy or a file: saves nothing more until the restart
        data = {}
        if path.is_file():
            data = self._read(path)
        try:
            self._build(data)
        except (TypeError, AttributeError, KeyError) as e:     # (a file of the wrong shape counts as damaged too)
            data = self._damaged(path, e) if data else {}
            try:
                self._build(data)
            except (TypeError, AttributeError, KeyError):
                self._build({})

    def _read(self, path: Path) -> dict:
        """The settings in the file. A file that can't be understood is moved aside (a copy
        takes its place); one that can't be opened right now (a virus scanner has it) is tried
        again for a moment and then reported, but never moved: today's changes are in it."""
        text = ""
        for attempt in range(READ_TRIES):
            try:
                text = path.read_text(encoding="utf-8")
                break
            except OSError as e:
                if attempt == READ_TRIES - 1:
                    raise OSError(f"Could not open {path} ({e}); it was left as it is") from e
                time.sleep(READ_WAIT)
            except ValueError as e:     # (not text)
                return self._damaged(path, e)
        try:
            data = json.loads(text)
            if not backups.valid(data, loose=True):
                raise ValueError("not Glowstage's settings")
        except ValueError as e:
            return self._damaged(path, e)
        return data

    def _damaged(self, path: Path, why) -> dict:
        """This file can't be used: it's kept aside under its own name, and the newest good copy (or nothing) is used."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        aside = path.with_suffix(f".broken-{stamp}.json")
        n = 1
        while aside.exists():
            n += 1
            aside = path.with_suffix(f".broken-{stamp}-{n}.json")
        try:
            path.replace(aside)
        except OSError as e:
            log.warning("Could not move %s aside (%s)", path, e)
        found = backups.newest_good(path)
        if found:
            self.recovered = backups.describe(*found)["saved"][:10]
            log.warning("Could not read %s (%s); brought back the copy %s", path, why, found[0].name)
            return found[1]
        log.warning("Could not read %s (%s); starting fresh", path, why)
        return {}

    def _build(self, data: dict) -> None:
        if data and "setup_done" not in data.get("settings", {}):
            # Someone who already used the app (or the older RGB Control) doesn't need the welcome tour.
            data.setdefault("settings", {})["setup_done"] = True
        old_presets = bool(data) and data.get("settings", {}).get("presets_version", 1) < PRESETS_VERSION
        merged = _merge(DEFAULTS, data)
        merged["settings"]["obs_scenes"] = obs.clean_scenes(
            merged["settings"].get("obs_scenes"), [p.get("name") for p in merged.get("presets") or [] if isinstance(p, dict)])
        if old_presets:
            merged["presets"] = upgrade_presets(merged["presets"])
            merged["settings"]["presets_version"] = PRESETS_VERSION
        self.data = merged
        if old_presets:
            self.save_soon()

    def __getitem__(self, key):
        return self.data[key]

    def save_soon(self, delay: float = 0.8) -> None:
        for fn in list(self.watchers):
            try:
                fn()
            except Exception:
                log.exception("Settings watcher failed")
        with self.lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(delay, self.save_now)
            self._timer.daemon = True
            self._timer.start()

    def text(self) -> str:
        """Everything, as the file holds it."""
        with self.lock:
            for attempt in range(5):
                try:    # (another thread may change a setting right now: then just try again)
                    return json.dumps(self.data, indent=2)
                except RuntimeError:
                    if attempt == 4:
                        raise
                    time.sleep(0.01)
        return ""

    def save_now(self) -> None:
        with self.lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            if self.closed:
                return
            try:
                self._write(self.text())
                self._save_failures = 0
            except Exception as e:
                # (the file held for a moment, by a virus scanner or a backup program, or the text couldn't be made:
                # try again shortly, rather than keep nothing until some later change asks for a save; a little
                # longer each time, so a save that keeps failing doesn't spin)
                self._save_failures += 1
                wait = min(5.0 * 2 ** (self._save_failures - 1), 60.0)
                log.warning("Settings couldn't be saved (%s); trying again in %d seconds", e, wait)
                self._timer = threading.Timer(wait, self.save_now)
                self._timer.daemon = True
                self._timer.start()

    def _write(self, text: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        backups.keep_daily(self.path)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.path)

    def export_text(self) -> str:
        """Everything, without the keys and passwords: for a file you save (backups.for_export)."""
        with self.lock:
            for attempt in range(5):
                try:    # (another thread may change a setting right now: then just try again)
                    return json.dumps(backups.for_export(self.data), indent=2)
                except RuntimeError:
                    if attempt == 4:
                        raise
        return "{}"

    def replace(self, data: dict) -> None:
        """Another copy takes this one's place (Setup → Backups): what's here now is kept as a
        copy first, and nothing more is saved, so the restart that follows loads the new one."""
        if not backups.valid(data):
            raise ValueError("That isn't Glowstage's settings")
        with self.lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._write(self.text())        # (the latest changes go into the copy too)
            backups.keep_before(self.path)
            self._write(json.dumps(data, indent=2))
            self.closed = True
        log.info("Settings replaced; restarting to load them")
