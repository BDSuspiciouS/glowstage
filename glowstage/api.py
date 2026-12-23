"""Methods the window's JavaScript calls through pywebview (window.pywebview.api.*)."""

from __future__ import annotations

import contextlib
import datetime
import functools
import inspect
import logging
import re
import threading
import time
import webbrowser
from pathlib import Path

import webview

from . import attention, automations, backups, battery, commandline, diagnostics, genre_install, huescenes, idledim, online, overview, paintkeys, palette, palette_text, screen, servicelink, setup_check, show, upcoming, wallpaper, weather, webfix, whatsnew, winutil
from .devices import openrgb_install as installer
from .manager import DeviceManager, friendly_error
from .paths import APP_NAME, DONATE, REPO, SETUP_INSTALLED, VERSION
from .away import SCOPES
from .gamekeys import clean_more
from .lockkeys import clean_color, clean_which
from .micmute import clean_key as clean_mic_key, clean_light as clean_mic_light
from .netwatch import clean_light as clean_net_light
from . import signalkeys
from .config import DEFAULTS
from .state import MODES
from .sun import SUN

log =logging.getLogger(__name__)

FILE_TYPES = ("Glowstage settings (*.json)", "All files (*.*)")
PICTURE_TYPES = ("Pictures (*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.gif)", "All files (*.*)")


def _picked(result) -> str:
    """The one path a file dialog gave ("" when cancelled): a tuple or a string, by dialog."""
    if isinstance(result, (tuple, list)):
        return str(result[0]) if result else ""
    return str(result or "")


def _documents() -> str:
    docs = Path.home() / "Documents"
    return str(docs if docs.is_dir() else Path.home())


# Python's own words for "that value is the wrong kind" (int("abc"), float(None) ...): not for a person to read.
_PYTHON_WORDS = re.compile(r"invalid literal|could not convert|cannot convert|unable to convert|not enough values|too many values|math domain|"
                           r"must be (?:str|an integer|a real number|int|real number|string|bytes)|argument must be|unhashable|"
                           r"not (?:subscriptable|iterable|callable)|no attribute", re.I)
# What a value of the wrong kind raises deeper in (a deliberate refusal is a ValueError or RuntimeError with its own words).
_WRONG_KIND = (TypeError, AttributeError, KeyError, IndexError, StopIteration, OverflowError, ZeroDivisionError, UnicodeError)
NOT_UNDERSTOOD = "Glowstage couldn't use what the window sent. Reload the window (or restart Glowstage) and try again."


# Settings that set_setting leaves alone: the keys, the microphone, the OBS scenes, the town, the sound alerts, the night limit,
# quiet hours, Someone's home, the colors and the pause have calls of their own, and the rest Glowstage keeps itself.
OWN_CALLS = ("hotkey_keys", "show_input", "obs_scenes", "weather_place", "sound_alerts", "clap", "night_limit", "quiet_hours", "ok_to_wake", "break_reminders", "presence",
             "presence_before", "show_colors", "show_colors_source", "recent_colors", "auto_paused_until", "night_skip_until", "active_preset", "first_run",
             "support_asked", "seen_version", "presets_version", "recent_presets",
             "recent_looks")   # (recent_presets and recent_looks: kept by the app as you use presets and looks)

NAME_MOST = 40      # the window's name fields (a preset, a light) stop at 40 letters
HUE_LIST_LIFE = 1800   # seconds the list of Hue scenes the window was shown can still be imported from (a window left open for a while asks again)


def _short(name, what: str, kept=()) -> str:
    """A name typed in a field: text, 40 letters at most (the field stops there too). A name that is
    there already may stay (an older version let a longer one through: "... copy" from Duplicate)."""
    if not isinstance(name, str):
        raise ValueError(f"Give the {what} a name")
    if len(name.strip()) > NAME_MOST and name.strip() not in kept:
        raise ValueError(f"A {what} name can be {NAME_MOST} letters at most")
    return name


def _number(value, lo: int, hi: int, what: str) -> int:
    """A whole number from a slider or a field (40, 40.7 or "40"), brought within lo..hi as a slider would.
    Not None, "abc", NaN or infinity."""
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError
        number = float(value)
        if number != number or abs(number) == float("inf"):
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError(f"{what} is a number from {lo} to {hi}") from None
    return int(round(min(hi, max(lo, number))))


def _flag(value) -> bool:
    """A switch: on or off, nothing else (the text "false" or "abc" would count as on)."""
    if value not in (True, False):
        raise ValueError("Choose on or off")
    return bool(value)


def _hex(value) -> str:
    """A color as #rrggbb in lower case (#f80 and ff8800 are fine too, as the lights read them)."""
    color = value.strip().lower().lstrip("#") if isinstance(value, str) else ""
    if re.fullmatch(r"[0-9a-f]{3}", color):
        color = "".join(c * 2 for c in color)
    if not re.fullmatch(r"[0-9a-f]{6}", color):
        raise ValueError("Use a hex color like #ff8800")
    return "#" + color


def _look(patch) -> dict:
    """A look from the window (color, brightness, effect ...), checked before any light gets it: a number
    within its range, a color as #rrggbb, a mode from the list. (A light's saved look must stay readable.)"""
    if not isinstance(patch, dict):
        raise ValueError(NOT_UNDERSTOOD)
    out = dict(patch)
    for key, lo, hi in (("brightness", 0, 100), ("speed", 1, 100), ("pulse", 0, 100)):
        if key in out:
            out[key] = _number(out[key], lo, hi, key.capitalize())
    for key in ("color", "color2", "paint_base"):
        if key in out:
            out[key] = _hex(out[key])
    if "on" in out:
        if out["on"] not in (True, False):
            raise ValueError("Choose on or off")
        out["on"] = bool(out["on"])
    if "mode" in out and out["mode"] not in MODES:
        raise ValueError("Choose a look from the list")
    if "effect" in out and not (isinstance(out["effect"], str) and 0 < len(out["effect"]) <= 64):
        raise ValueError("Choose a look from the list")
    if "native" in out and not (out["native"] is None or (isinstance(out["native"], str) and len(out["native"]) <= 120)
                                or (isinstance(out["native"], int) and not isinstance(out["native"], bool))):
        raise ValueError("Choose a look from the list")
    if "palette" in out and not (out["palette"] is None or (isinstance(out["palette"], int) and not isinstance(out["palette"], bool))):
        raise ValueError("Choose a palette from the list")
    if "my_colors" in out:      # your own colors for the looks: none, or 2 to 5 as #rrggbb
        out["my_colors"] = show.clean_show_colors(out["my_colors"])
    if "paint" in out and not isinstance(out["paint"], dict):
        raise ValueError(NOT_UNDERSTOOD)
    if "follow" in out and not (isinstance(out["follow"], str) and len(out["follow"]) <= 200):     # (the light "Same as another light" shows: its id)
        raise ValueError("Choose a light from the list")
    return out


def _safe(fn):
    shape = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args):
        try:
            try:
                shape.bind(self, *args)     # (a window a version behind or ahead sends too few or too many)
            except TypeError:
                raise ValueError(NOT_UNDERSTOOD) from None
            # (every call from the window is you: a change nobody else claims is logged that way)
            manager = getattr(self._app, "manager", None)
            with webfix.track(fn.__name__), (manager.cause("You, in the window") if isinstance(manager, DeviceManager) else contextlib.nullcontext()):
                result = fn(self, *args)
            return {"ok": True, "result": result}
        except Exception as e:
            if isinstance(e, _WRONG_KIND) or (isinstance(e, ValueError) and _PYTHON_WORDS.search(str(e))):
                log.warning("api %s failed on what the window sent: %s: %s", fn.__name__, type(e).__name__, e,
                            exc_info=not isinstance(e, ValueError))
                return {"ok": False, "error": NOT_UNDERSTOOD}
            log.warning("api %s failed: %s", fn.__name__, e)
            return {"ok": False, "error": friendly_error(e) if isinstance(e, OSError) else str(e)}
    return wrapper


class Api:
    def __init__(self, app):
        self._app = app  # underscore: pywebview must not expose this to JS
        self._picked_file = None    # the settings file chosen to load (Setup → Backups)
        self._check_run = None      # the latest "Check my setup" (setup_check.Run)
        self._restarting = False    # a restart is on its way (a second click must not start another)
        self._openrgb_busy = threading.Lock()   # held while OpenRGB is being restarted
        self._hue_scenes: tuple[float, dict] | None = None   # the Hue scenes the window was just shown (when, by id): only these can be imported

    @property
    def _m(self):
        return self._app.manager

    def _light(self, dev_id) -> str:
        """The id of a light (or hub) Glowstage has right now."""
        if not isinstance(dev_id, str) or not (dev_id in self._m.devices or dev_id in self._m.hubs):
            raise ValueError("That light isn't there any more")
        return dev_id

    @_safe
    def get_state(self, since=None):
        """Everything the window shows. With `since` (the revision the window has), and nothing
        changed since, only the parts that change all the time: a small answer every second
        instead of every light, preset and effect."""
        history = self._m.undo_history()
        extra = {"settings": {**self._app.config["settings"], "autostart": winutil.autostart_enabled()},
                 "hotkeysTaken": [{"id": a, "label": self._app.hotkeys.label(a), "key": k}
                                  for a, k in self._app.hotkeys.taken.items()],
                 "hotkeyKeys": [{"id": a["id"], "label": a["label"], "key": a["key"]}
                                for a in self._app.hotkeys.actions() if a["key"]],
                 "about": {"name": APP_NAME, "version": VERSION, "repo": f"https://github.com/{REPO}",
                           "donate": self._app.online.donate_links(), "commandLine": commandline.help_for_window()},
                 "update": self._app.online.update(),
                 "updating": self._app.updater.describe(),
                 "service": {"setup": SETUP_INSTALLED, **servicelink.describe(),
                             **({"lights": servicelink.lights_last()} if servicelink.lights_last() else {})},     # (Glowstage Service: Setup → App says whether it runs, and what it did with the lights last)
                 "updateResult": self._app.update_result,
                 "recovered": self._app.config.recovered,
                 "canUndo": bool(history["steps"]),
                 "history": history,
                 "lastChange": self._m.last_change(),     # (just the newest; the whole list is change_log, asked for when the dialog opens)
                 "automaticCount": len(overview.automatic_overview(self._m)),     # (only how many; the list is automatic_overview, asked for when the dialog opens)
                 "sun": SUN.describe(),
                 "scheduleToday": self._m.schedule_today_texts(),     # (under each schedule with a leeway: "Today at 23:12")
                 "weather": self._m.engine.weather.describe(),
                 "appColor": self._m.engine.appcolor.describe(),
                 "album": self._m.engine.album.describe(),
                 "sleep": self._m.sleep.describe(),
                 "wake": self._m.wake.describe(),
                 "cycle": self._m.cycle.describe(),
                 "focus": self._m.focus.describe(),
                 "countdown": self._m.countdown.describe(),
                 "breathe": self._m.breathe.describe(),
                 "newYear": self._m.newyear.describe(),
                 "night": self._m.night.describe(),
                 "okToWake": self._m.oktowake.describe(),
                 "breakReminders": self._m.reminders.describe(),
                 "quietHours": self._m.quiet.describe(),
                 "showCalm": self._m.engine.showcalm.describe(),     # (the Light show page's "Calmer now" note)
                 "presence": self._m.presence.describe(),
                 "lockKeys": self._m.locks.describe(),
                 "micMute": self._m.micmute.describe(),
                 "signalKeys": self._m.signalkeys.describe(),
                 "busy": self._m.busy.describe(),
                 "netWatch": self._m.netwatch.describe(),
                 "rainWatch": self._m.rainwatch.describe(),
                 "airWatch": self._m.airwatch.describe(),
                 "battery": self._m.battery.describe(),
                 "volumeKeys": self._m.volume.describe(),
                 "timerKeys": self._m.timerkeys.describe(),
                 "hotkeyGlow": self._m.hotkeyglow.describe(),
                 "gameKeys": self._m.gamekeys.describe(),
                 "attention": self._m.attention.describe(),
                 "soundAlerts": self._m.soundalerts.describe(),
                 "clap": self._m.clap.describe(),
                 "wallpaper": self._m.wallpaper.describe(),
                 "askSupport": self._ask_support(),
                 "whatsNew": whatsnew.card(self._app.config["settings"]),
                 "restartedAfter": getattr(self._app, "restarted_after", None),
                 "remote": self._app.remote.describe()}
        if since is not None and since == self._m.revision:
            return {**self._m.live_status(), **extra, "same": True}
        return {**self._m.snapshot(), **extra}

    @_safe
    def get_live(self):
        """What each light running an app effect shows right now (the stage view polls this)."""
        return self._m.engine.live()

    @_safe
    def set_stage(self, dev_id, span):
        if span is not None and not (isinstance(span, (list, tuple)) and 2 <= len(span) <= 3
                                     and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf") for v in span[:2])):
            raise ValueError("A light's place on the stage is a start and an end")
        self._m.set_stage(self._light(dev_id), span)

    @_safe
    def reset_stage(self):
        self._m.reset_stage()

    @_safe
    def set_schedules(self, items):
        self._m.set_schedules(items)

    @_safe
    def schedule_once(self, when, action, lights="all"):
        """Ctrl+K "at 21:00 cozy": one entry that runs once at `when` ("2026-12-01T21:00", up to a week ahead)
        and then shows "Ran on ...". Answers {"entry": ...}: what Undo hands to unschedule_once."""
        return {"entry": self._m.add_once_schedule(when, action, lights)}

    @_safe
    def unschedule_once(self, entry):
        """Undo for schedule_once: remove that entry, if it is still there and hasn't run."""
        self._m.remove_once_schedule(entry)

    @_safe
    def skip_next_schedule(self, index, entry):
        """The entry's next time doesn't run. `entry` is the entry as the window shows it: if the list
        changed since (another place saved it), the one that matches is used, or nothing happens."""
        return self._m.skip_next_schedule(index, entry)

    @_safe
    def unskip_schedule(self, index, entry):
        """Take that skip back. Same way of finding the entry as skip_next_schedule."""
        self._m.unskip_schedule(index, entry)

    @_safe
    def start_sleep_timer(self, minutes):
        """The lights that are on fade out and switch off after `minutes`."""
        self._m.sleep.start(minutes)

    @_safe
    def cancel_sleep_timer(self):
        self._m.sleep.cancel()

    @_safe
    def set_busy(self, minutes=None):
        """I'm busy: the busy light turns red, until you say you're free or for this many minutes (1 to 480). busy.py"""
        return {"text": self._m.busy.busy(minutes)}

    @_safe
    def set_free(self):
        """I'm free: the busy light goes dark, or soft green when you chose that."""
        return {"text": self._m.busy.free()}

    @_safe
    def start_cycle(self, names, minutes, shuffle=False):
        """Presets in turn: the first one now, then the next every `minutes` (cycle.py)."""
        with self._m.remembered("Presets in turn"):      # (the first one is a change by hand: Undo goes back to before it)
            self._m.cycle.start(names, minutes, shuffle)

    @_safe
    def stop_cycle(self):
        self._m.cycle.cancel()

    @_safe
    def start_focus(self, work, rest, rounds, look=""):
        """Focus timer: work, a break the lights show in green, a few rounds (focus.py)."""
        with self._m.remembered("Focus timer"):      # (the work light is a change by hand: Undo goes back to before it)
            self._m.focus.start(work, rest, rounds, look)

    @_safe
    def start_countdown(self, minutes, label=""):
        """Countdown: a kitchen timer, the lights pulse orange when it ends (countdown.py). Changes nothing in the lights now."""
        return {"id": self._m.countdown.start(minutes, label)}

    @_safe
    def stop_countdown(self, countdown_id=None):
        """Drop one countdown (or all of them): it runs or it rings."""
        self._m.countdown.cancel(countdown_id)

    @_safe
    def done_countdown(self, countdown_id=None):
        """Done: end the countdowns that ring (the one, or all)."""
        self._m.countdown.done(countdown_id)

    @_safe
    def start_breathe(self, pattern="calm", minutes=3, color="", group=""):
        """Breathe with your lights: a short guided breathing exercise in light (breathe.py)."""
        with self._m.remembered("Breathing exercise"):      # (the calm look is a change by hand: Undo goes back to before it)
            self._m.breathe.start(pattern, minutes, color, group)

    @_safe
    def stop_breathe(self):
        self._m.breathe.cancel()

    @_safe
    def try_newyear(self):
        """Count down ten seconds and see 30 seconds of fireworks right now (newyear.py)."""
        with self._m.remembered("New year countdown"):      # (the countdown is a change by hand: Undo goes back to before it)
            self._m.newyear.try_now()

    @_safe
    def stop_newyear(self):
        self._m.newyear.cancel()

    @_safe
    def pause_automatic(self, minutes):
        """No automatic look for an hour, three, or until tomorrow ("tomorrow"): when it's over."""
        return self._m.automations.pause(minutes)

    @_safe
    def resume_automatic(self):
        self._m.automations.resume()

    @_safe
    def set_night_limit(self, on, start, end, top):
        """The night limit: from `start` to `end` no light above `top` percent (night.py)."""
        self._m.night.configure(on, start, end, top)

    @_safe
    def set_quiet_hours(self, on, start, end, baby, scripts, same_as_night):
        """Quiet hours: from `start` to `end` what flashes the lights by itself stays dark (quiet.py)."""
        self._m.quiet.configure(on, start, end, baby, scripts, same_as_night)

    @_safe
    def set_ok_to_wake(self, on, light, bed, wake, days, dim, minutes):
        """OK to wake: one lamp shows a dim amber from `bed` and a calm green from `wake` (oktowake.py)."""
        self._m.oktowake.configure(on, light, bed, wake, days, dim, minutes)

    @_safe
    def try_ok_to_wake(self):
        """Amber for 5 seconds, then green for 5, on the lamp you picked."""
        self._m.oktowake.try_now()

    @_safe
    def stop_ok_to_wake(self):
        """Stop what OK to wake shows: the lamp goes back to how it was (it stays so tonight)."""
        self._m.oktowake.cancel()

    @_safe
    def set_break_reminders(self, look, stand, water, lights):
        """Break reminders: your lights pulse softly to look away, stand up or drink water (reminders.py). Each kind is {"on", "every"}."""
        self._m.reminders.configure(look, stand, water, lights)

    @_safe
    def try_break_reminder(self, kind):
        """Show the pulse of one break reminder now ("look", "stand" or "water")."""
        self._m.reminders.try_now(kind)

    @_safe
    def sound_alert_inputs(self):
        """The PC's microphones for Setup → Automatic → Sound alerts (listing opens none)."""
        found = self._m.engine.audio.microphones()
        return {"inputs": [{"id": m["id"], "name": m["name"], "default": m["id"] == found["default"]} for m in found["inputs"]]}

    @_safe
    def set_sound_alerts(self, patch):
        """Sound alerts (sound_alerts.py): any of {"on", "mic", "lights", "kinds": {key: {"on", "color", "lights"}}} (a kind's lights: "" is the general choice, "all", "group:<name>" or "light:<id>")."""
        self._m.soundalerts.configure(patch)

    @_safe
    def set_clap(self, patch):
        """Clap twice to switch the lights (clap.py): any of {"on", "lights": "room" | "all" | "group:<name>", "test": true | false}.
        The microphone is the one chosen for sound alerts (set_sound_alerts)."""
        self._m.clap.configure(patch)

    @_safe
    def test_sound_alert(self, kind):
        """Show one kind's pulse now, as an alert would. How many lights pulse."""
        return self._m.soundalerts.test(str(kind))

    @_safe
    def set_presence(self, on, lights, groups, when, at, off):
        """Someone's home while you're away: the room's lights (or your groups) come on in the
        evening and go off at night at slightly different times each day (presence.py)."""
        self._m.presence.configure(on, lights, groups, when, at, off)

    @_safe
    def stop_presence(self):
        """Stop Someone's home mode: the lights go back to how they were."""
        self._m.presence.stop_now()

    @_safe
    def skip_night_limit(self):
        """"Not tonight": no night limit until the morning."""
        self._m.night.skip_tonight()

    @_safe
    def skip_focus(self):
        self._m.focus.skip()

    @_safe
    def stop_focus(self):
        self._m.focus.cancel()

    @_safe
    def cancel_wake(self):
        """Stop the wake-up light: its lights go back to how they were before it started."""
        self._m.wake.cancel()

    @_safe
    def set_app_looks(self, items):
        self._m.set_app_looks(items)

    @_safe
    def open_apps(self):
        """The apps open right now, to pick one for Setup → Automatic → Apps."""
        return automations.open_apps()

    @_safe
    def set_show_excluded(self, ids):
        if ids is not None and not (isinstance(ids, (list, tuple)) and all(isinstance(i, str) and len(i) <= 200 for i in ids)):
            raise ValueError(NOT_UNDERSTOOD)
        self._m.set_show_excluded(ids)

    @_safe
    def set_show_colors(self, colors):
        """The light show in your own colors: 2 to 5 as #rrggbb, or none to let the music pick them."""
        settings = self._app.config["settings"]
        settings["show_colors"] = show.clean_show_colors(colors)
        settings["show_colors_source"] = "mine" if settings["show_colors"] else "music"     # (picking colors turns My colors on, clearing them lets the music pick)
        self._app.config.save_soon()

    @_safe
    def set_show_colors_source(self, source):
        """Where the light show's colors come from: "music" (its own for each style), "mine" (the colors you
        picked: only when there are some) or "album" (the cover of what's playing, changing with each song).
        Your own colors are kept while the cover is used, and given up when the music picks."""
        if source not in show.SHOW_COLOR_SOURCES:
            raise ValueError("Choose the colors from the list")
        settings = self._app.config["settings"]
        if source == "mine" and not show.clean_show_colors(settings.get("show_colors")):
            raise ValueError("Pick your colors first")
        if source == "music":
            settings["show_colors"] = []
        settings["show_colors_source"] = source
        self._app.config.save_soon()

    @_safe
    def read_palette_text(self, text, limit=palette_text.MAX_COLORS, least=1):
        """Paste colors: the colors in some text (hex codes, rgb(), hsl(), a coolors.co link), for the
        window's preview and for Use. Nothing is saved and nothing is fetched: see palette_text.py.
        The answer says if it can be used (`problem` is empty) and what to tell the person."""
        if not isinstance(text, str):
            raise ValueError(NOT_UNDERSTOOD)
        for n in (limit, least):
            if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= palette_text.MAX_COLORS):
                raise ValueError(NOT_UNDERSTOOD)
        return palette_text.read(text, limit, least)

    @_safe
    def colors_from_text(self, text):
        """Pasted colors on the lights that are on, spread the way a picture's colors are (Undo like a
        preset): the same answer as colors_from_picture, without a picture."""
        if not isinstance(text, str):
            raise ValueError(NOT_UNDERSTOOD)
        found = palette_text.read(text, palette.COLORS, 1)
        if found["problem"]:
            raise ValueError(found["problem"])
        self._m.remember("Pasted colors")
        if not self._m.light_from_colors(found["colors"], "Pasted colors"):
            raise ValueError("Switch a light on first, then try again")
        return {"colors": found["colors"], "name": "Pasted colors", "thumb": "", "note": found["note"]}

    @_safe
    def set_show_sync(self, ms):
        self._m.set_show_sync(None if ms is None else _number(ms, -1000, 1000, "The delay"))     # (None: back to the automatic guess)

    @_safe
    def show_inputs(self):
        """The PC's microphones and the programs with sound open, for "Listen to" on the Light show page (listing opens none)."""
        return self._m.show_inputs()

    @_safe
    def set_show_input(self, value):
        """What the light show listens to: "" (what the PC plays), "default", a microphone's id or "app:<exe>" (one program)."""
        self._m.set_show_input(value)

    def _ask_support(self) -> bool:
        """Show the support card? Once, after five days of use (and again a month after "Later")."""
        s = self._app.config["settings"]
        asked, first = s.get("support_asked", ""), s.get("first_run", "")
        today = datetime.date.today().isoformat()
        if asked in ("never", "done") or not first or not self._app.online.donate_links():
            return False
        if asked.startswith("later:"):
            return today >= asked[6:]
        return (datetime.date.today() - datetime.date.fromisoformat(first)).days >= 5

    @_safe
    def remote_set(self, on):
        """Setup → Phone remote: listen on the home network for the phone page, or stop."""
        self._app.remote.set_on(_flag(on))

    @_safe
    def remote_new_link(self):
        self._app.remote.new_link()

    @_safe
    def remote_qr(self):
        """The phone remote's link as a QR code (SVG)."""
        return self._app.remote.qr_svg()

    @_safe
    def diagnostics(self):
        """Report a problem: the summary that goes with it, to read before sending."""
        return diagnostics.report(self._app)

    @_safe
    def report_problem(self):
        """A new GitHub issue with the summary filled in (the browser shows it before it's sent)."""
        webbrowser.open(diagnostics.issue_url(diagnostics.report(self._app)))

    @_safe
    def setup_check_start(self):
        """Setup → App → Check my setup: run the checks (on their own threads, within a few seconds)."""
        if self._check_run is not None and not self._check_run.done:
            return      # (a double click: the checks that are running are the ones to wait for)
        self._check_run = setup_check.Run(self._app).start()

    @_safe
    def setup_check_state(self):
        """The rows so far (each pending until its check is in), and the text to copy once all are."""
        if self._check_run is None:
            self._check_run = setup_check.Run(self._app).start()
        return self._check_run.state()

    @_safe
    def setup_check_do(self, name):
        """A button on a result: only what setup_check.ACTIONS names, and only what Setup does too."""
        todo = {"start_openrgb": lambda: self.openrgb_restart(False),
                "admin_openrgb": lambda: self.openrgb_restart(True),
                "search": self.search,
                "check_updates": self.check_online,
                "open_releases": lambda: self.open_link(f"https://github.com/{REPO}/releases"),
                "game_cs2": self.games_connect,
                "game_dota": self.games_dota_connect,
                "game_rl": self.games_rl_connect}.get(name)
        if todo is None:
            raise ValueError("Glowstage doesn't know that action")
        done = todo()
        if isinstance(done, dict) and done.get("ok") is False:
            raise ValueError(done.get("error") or "That didn't work")

    @_safe
    def list_backups(self):
        """Setup → Backups: the copies of the settings there are, newest first."""
        return backups.listing(self._app.config.path)

    @_safe
    def restore_backup(self, name):
        """Bring back one of the copies: Glowstage restarts with it (what's here now is kept)."""
        path = backups.find(self._app.config.path, name)
        data = backups.read(path) if path else None
        if not data:
            raise ValueError("That copy can't be read")
        self._load(data)

    @_safe
    def export_settings(self):
        """Save the presets, lights and settings to a file, to take to another PC ("" if cancelled)."""
        path = _picked(self._app.window.create_file_dialog(
            webview.FileDialog.SAVE, directory=_documents(), file_types=FILE_TYPES,
            save_filename=f"Glowstage settings {datetime.date.today().isoformat()}.json"))
        if not path:
            return ""
        Path(path).write_text(self._app.config.export_text(), encoding="utf-8")   # (without keys and passwords)
        return Path(path).name

    @_safe
    def pick_settings_file(self):
        """Choose a file of settings to load: what's in it, to confirm first (None if cancelled)."""
        path = _picked(self._app.window.create_file_dialog(
            webview.FileDialog.OPEN, directory=_documents(), file_types=FILE_TYPES))
        if not path:
            return None
        data = backups.read(Path(path))
        if data is None:
            raise ValueError(f"{Path(path).name} doesn't hold Glowstage's settings")
        self._picked_file = Path(path)
        return backups.describe(Path(path), data)

    @_safe
    def load_settings_file(self):
        """Load the file picked with pick_settings_file: Glowstage restarts with it."""
        data = backups.read(self._picked_file) if self._picked_file else None
        if not data:
            raise ValueError("Choose the file again")
        self._load(backups.from_elsewhere(data, self._app.config.data))     # (this PC's OpenRGB, remote, connections stay)

    def _load(self, data):
        if self._restarting:
            raise ValueError("Glowstage is already restarting")
        self._app.config.replace(data)
        self._restart_soon()

    def _restart_soon(self):
        """Answer the page first; the restart comes a moment later (once, however often it is asked for)."""
        self._restarting = True

        def go():
            try:
                self._app.restart(show=True)
            finally:
                self._restarting = False     # (it didn't happen after all: the next try may)
        threading.Timer(0.3, go).start()

    @_safe
    def whats_new_seen(self):
        """The "what's new" card was read: not again for this version."""
        self._app.config["settings"]["seen_version"] = VERSION
        self._app.config.save_soon()

    @_safe
    def restarted_seen(self):
        """The "started again" note on Home was read or dismissed: not again (a page that loads again gets none)."""
        self._app.restarted_after = None

    @_safe
    def remember_color(self, hex):
        """A color set by hand (wheel, hex field, white slider): kept as one of the last 8."""
        c = str(hex or "").strip().lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", c):
            raise ValueError("Use a hex color like #ff8800")
        s = self._app.config["settings"]
        s["recent_colors"] = ([c] + [x for x in s.get("recent_colors", []) if x != c])[:8]
        self._app.config.save_soon()

    @_safe
    def support_answer(self, answer):
        """The support card: "later" (ask again in a month), "never", or "done" (they gave)."""
        s = self._app.config["settings"]
        if answer == "later":
            s["support_asked"] = "later:" + (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
        elif answer in ("never", "done"):
            s["support_asked"] = answer
        else:
            raise ValueError("Choose Later, Never or Done")
        self._app.config.save_soon()

    @_safe
    def open_link(self, url):
        """Open the project page, its releases, a support page or the enhanced genre AI's model
        and license pages in the browser (only those, nothing else)."""
        url = str(url or "")
        fixed = {f"https://github.com/{REPO}", f"https://github.com/{REPO}/releases",
                 f"https://github.com/{REPO}/issues/new/choose", *DONATE.values(),
                 genre_install.INFO["aboutUrl"], genre_install.INFO["licenseUrl"]}
        update = self._app.online.update() or {}
        if url and (url in fixed or url == update.get("url")
                    or (online.allowed(url) and any(d["url"] == url for d in self._app.online.donate_links()))):
            webbrowser.open(url)
            return
        raise ValueError("That link isn't one Glowstage opens")

    @_safe
    def update(self, ids, patch, named=False):
        patch = _look(patch)
        if ids is not None and not (isinstance(ids, (list, tuple)) and all(isinstance(i, str) for i in ids)):
            raise ValueError(NOT_UNDERSTOOD)
        if ids and not any(i in self._m.devices for i in ids):
            raise ValueError("That light isn't there any more")
        self._m.check_follow(ids or None, patch, bool(named) and bool(ids))      # (a light that would follow itself, round and round: a plain no, before anything changes)
        # Everything (or a group) on or off, or a new effect: something to undo. (Not every step
        # of a slider, nor one light's own power button.)
        if "mode" in patch or "effect" in patch or (set(patch) <= {"on"} and (not ids or len(ids) > 1)):
            self._m.remember(self._m.describe_change(ids or None, patch))
        # named: the window says these are the lights you picked yourself (a tile, its panel, a
        # command that names one), so a light you leave alone changes too. Without it (all lights,
        # a group) such a light is skipped.
        self._m.update(ids or None, patch, by_hand=bool(named) and bool(ids))

    @_safe
    def set_locked(self, dev_id, locked):
        """Leave a light alone (it changes only when you change it yourself), or let Glowstage change it again."""
        self._m.set_locked(dev_id, _flag(locked))

    @_safe
    def change_log(self):
        """"Why did my lights change?": the last changes, newest first (when, what, what did it)."""
        return self._m.change_log()

    @_safe
    def automatic_overview(self):
        """"What's switched on": everything automatic that is on now, what runs now first, each with a line and where its setting is (overview.py)."""
        return overview.automatic_overview(self._m)

    @_safe
    def automatic_switch(self, id_, on):
        """A switch or Stop in "What's switched on": off (or back on) what that item stands for. The answer is the list as it is now."""
        if not isinstance(id_, str) or len(id_) > 60:
            raise ValueError(NOT_UNDERSTOOD)
        self._m.automatic_switch(id_, _flag(on), self)
        return overview.automatic_overview(self._m)

    @_safe
    def upcoming(self):
        """Home's "Coming up" card: what the lights will still do in the next 24 hours, soonest first (upcoming.py)."""
        return upcoming.upcoming(self._m)

    @_safe
    def undo(self):
        """Back to the lights as they were before the last big change by hand (again: one more step back)."""
        if not self._m.undo():
            raise ValueError("There's nothing to undo")

    @_safe
    def undo_to(self, step_id):
        """Back to the lights as they were just before one step of the history (and every step after it)."""
        if isinstance(step_id, bool) or not isinstance(step_id, int) or not self._m.undo_to(step_id):
            raise ValueError("That step isn't in the history any more")

    @_safe
    def redo(self):
        """One step forward again after Undo."""
        if not self._m.redo():
            raise ValueError("There's nothing to redo")

    @_safe
    def paint_keys(self, dev_id):
        """The keys of a keyboard, for painting it (paintkeys.py): where each is and which pixel it is."""
        dev = self._m.devices.get(dev_id)
        if dev is None or not paintkeys.has_keys(dev):
            raise ValueError("Glowstage doesn't know the keys of that light")
        return paintkeys.describe(dev)

    @_safe
    def native_options(self, dev_id):
        return self._m.native_options(self._light(dev_id))

    @_safe
    def apply_preset(self, name):
        self._known_preset(name)       # (one that was just deleted or renamed: an error, not a silent nothing that also ends Redo)
        self._m.remember(f"Preset {name}")
        self._m.apply_preset(name)

    @_safe
    def next_preset(self):
        """The next preset in the list, round the corner at the end (Ctrl+K "next preset"; the hotkey, the
        command line and the link do the same). One Undo step."""
        if not self._m.preset_names():
            raise ValueError("There are no presets yet")
        self._m.step_preset(1)

    @_safe
    def pick_picture(self):
        """Choose a picture to light the room from: its path (None if cancelled)."""
        path = _picked(self._app.window.create_file_dialog(
            webview.FileDialog.OPEN, directory=_documents(), file_types=PICTURE_TYPES))
        return path or None

    @_safe
    def colors_from_picture(self, path):
        """The picture's main colors, now on the lights (Undo like a preset), with a name to save
        them under and a small copy of the picture for the window."""
        img = palette.read(str(path))
        colors = palette.main_colors(img)
        self._m.remember("Colors from a picture")
        if not self._m.light_from_colors(colors):
            raise ValueError("Switch a light on first, then try again")
        stem = Path(str(path)).stem.replace("_", " ").strip()[:40]
        return {"colors": colors, "name": stem[:1].upper() + stem[1:], "thumb": palette.thumbnail_url(img)}

    @_safe
    def colors_from_wallpaper(self):
        """The colors of the desktop wallpaper, now on the lights (Undo like a preset): the same
        answer as colors_from_picture."""
        colors, img = self._m.light_from_wallpaper()
        return {"colors": colors, "name": wallpaper.NAME, "thumb": palette.thumbnail_url(img)}

    @_safe
    def start_wallpaper_follow(self):
        """Keep the lights in the colors of the wallpaper as it changes (wallpaper.py)."""
        self._m.wallpaper.start()

    @_safe
    def stop_wallpaper_follow(self):
        self._m.wallpaper.cancel()

    @_safe
    def save_preset(self, name, ids=None):
        self._m.save_preset(_short(name, "preset", self._m.preset_names()), ids)

    @_safe
    def rename_preset(self, old, new):
        self._m.rename_preset(old, _short(new, "preset", [old]))

    @_safe
    def move_preset(self, name, step):
        self._m.move_preset(name, _number(step, -1000, 1000, "The step"))

    @_safe
    def duplicate_preset(self, name):
        """A copy of a preset right after it: the copy's name."""
        return self._m.duplicate_preset(name)

    def _known_preset(self, name) -> str:
        if not isinstance(name, str) or name not in self._m.preset_names():
            raise ValueError("There's no such preset")
        return name

    @_safe
    def preset_command(self, name):
        """The command line that applies a preset (Glowstage.exe --preset "Name"), to paste anywhere."""
        return commandline.command_text("--preset", self._known_preset(name))

    @_safe
    def preset_shortcut(self, name):
        """A shortcut on the Desktop that applies a preset: its name, as the Desktop shows it."""
        return winutil.make_command_shortcut(self._known_preset(name), ["--preset", name]).stem

    @_safe
    def preset_code(self, name):
        """A preset as a short text code to share (no light is named in it)."""
        return self._m.preset_code(name)

    @_safe
    def preview_code(self, code):
        """What a pasted code would do on these lights, without changing anything."""
        return self._m.preview_preset_code(code)

    @_safe
    def add_preset_from_code(self, code, name=None):
        """A pasted code as a preset on these lights: the name it got."""
        return self._m.add_preset_from_code(code, name)

    @_safe
    def hue_scenes(self):
        """The scenes on your paired Hue bridge, to pick from (Presets → Import Hue scenes): each with its name, its
        room, a small preview of its colors, how many of its lights Glowstage has and which it hasn't. Asks only
        the bridge on your own network."""
        shown, keep = huescenes.listing(self._m)
        self._hue_scenes = (time.monotonic(), keep)
        return shown

    @_safe
    def import_hue_scenes(self, ids):
        """The scenes ticked in that list as presets, each setting only its own lights: the names they got
        (a name that is taken gets a 2, nothing is saved over) and how many lights the scenes had that
        Glowstage hasn't. Only ids from the list the window was just shown."""
        seen = self._hue_scenes
        if seen is None or time.monotonic() - seen[0] > HUE_LIST_LIFE:
            raise ValueError("Open the list of Hue scenes again first")
        known = seen[1]
        chosen = huescenes.check_ids(ids, known)
        if any(known[i].get("imported") for i in chosen):     # (a second click, or a second window on the same list)
            raise ValueError("Those scenes are imported already. Open the list again to import them once more")
        names = self._m.add_scene_presets([(known[i]["wanted"], known[i]["states"]) for i in chosen])
        if not names:
            raise ValueError("Those scenes have none of the lights Glowstage has now")
        for i in chosen:
            known[i]["imported"] = True
        return {"names": names}

    # ---- your own groups of lights (Setup → Lights → Your groups, Home) ------------------------

    @_safe
    def create_group(self, name, ids):
        return self._m.create_group(name, ids)

    @_safe
    def rename_group(self, old, new):
        self._m.rename_group(old, new)

    @_safe
    def set_group_lights(self, name, ids):
        self._m.set_group_lights(name, ids)

    @_safe
    def group_uses(self, name):
        """Like preset_uses, for one of your groups."""
        return self._m.group_uses(name)

    @_safe
    def delete_group(self, name):
        self._m.delete_group(name)

    @_safe
    def move_group(self, name, step):
        self._m.move_group(name, _number(step, -1, 1, "The step"))

    @_safe
    def group_power(self, name, on):
        """A group's lights on or off (Undo takes it back, even for a group of one light)."""
        return self._m.set_group_power(name, _flag(on))    # (how many lights it left alone)

    @_safe
    def group_brightness(self, name, value):
        """The brightness of a group's lights that are on (a slider: no Undo for each step)."""
        return self._m.set_group_brightness(name, _number(value, 1, 100, "Brightness"), undo=False)

    @_safe
    def use_look_on(self, dev_id, where, with_brightness):
        """One light's look on other lights, as one change that Undo takes back: where is
        {"kind": "all" | "pc" | "room"}, {"kind": "group", "name"} or {"kind": "lights", "ids"}.
        Says how many took it, what the log says, and which were left out or got the nearest look."""
        if not isinstance(dev_id, str) or dev_id not in self._m.devices:
            raise ValueError("That light isn't there any more")
        if not isinstance(where, dict) or where.get("kind") not in ("all", "pc", "room", "group", "lights"):
            raise ValueError("Choose where to put the look")
        clean = {"kind": where["kind"]}
        if clean["kind"] == "group":
            name = where.get("name")
            if not isinstance(name, str) or len(name) > 200:
                raise ValueError("There's no such group")
            clean["name"] = name
        elif clean["kind"] == "lights":
            ids = where.get("ids")
            if not isinstance(ids, list) or not ids or len(ids) > 500 or not all(isinstance(i, str) for i in ids):
                raise ValueError("Choose at least one light")
            clean["ids"] = ids
        return self._m.use_look_on(dev_id, clean, _flag(with_brightness))

    @_safe
    def nudge_brightness(self, delta):
        """Every light that is on a bit brighter or darker (the + and - keys in the window)."""
        self._m.nudge_brightness(_number(delta, -100, 100, "The step"))

    @_safe
    def preset_uses(self, name):
        """Where a preset is used and what happens there without it, for the window that asks to delete it."""
        return self._m.preset_uses(name)

    @_safe
    def delete_preset(self, name):
        self._m.delete_preset(name)

    @_safe
    def undo_preset(self):
        """The preset you saved over or deleted last, back as it was. Its name."""
        return self._m.undo_preset()

    @_safe
    def pair(self, dev_id):
        self._m.pair(dev_id)

    @_safe
    def pair_nanoleaf(self, dev_id):   # older UI name
        self._m.pair(dev_id)

    @_safe
    def search(self):
        self._m.search()

    @_safe
    def retry_lights(self, ids=None):
        """"Try again" for lights that don't answer: all of them (None), or the ones named."""
        if ids is not None:
            if not isinstance(ids, list):
                raise ValueError("Choose a light")
            ids = [self._light(i) for i in ids]
        self._m.retry_lights(ids)

    @_safe
    def set_dmx_fixtures(self, hub_id, fixtures):
        self._m.set_dmx_fixtures(hub_id, fixtures)

    @_safe
    def add_device(self, kind, values):
        return self._m.add_manual(kind, values)

    @_safe
    def rename(self, dev_id, name):
        light = self._light(dev_id)
        self._m.rename(light, _short(name, "light", [self._m.config["names"].get(light, "")]))

    @_safe
    def set_hidden(self, dev_id, hidden):
        hidden = _flag(hidden)
        if hidden:
            self._light(dev_id)      # (a light that isn't there can't be hidden; one that is gone may be shown again)
        elif not isinstance(dev_id, str):
            raise ValueError("That light isn't there any more")
        self._m.set_hidden(dev_id, hidden)

    @_safe
    def identify(self, dev_id):
        """Flash one light for a few seconds so you can see which one it is."""
        self._m.identify(dev_id)

    @_safe
    def set_balance(self, dev_id, warmth, top):
        self._m.set_balance(dev_id, warmth, top)

    @_safe
    def set_nanoleaf_touch(self, dev_id, on, actions):
        """What a tap, a double tap or a swipe on a Nanoleaf's panels does: `on` and {"tap": "lights", "up": "preset:Cozy", ...}
        (only what the window offers; a preset that exists)."""
        self._m.nanotouch.set_settings(self._light(dev_id), {"on": on, "actions": actions})

    @_safe
    def set_color_order(self, dev_id, order):
        """Which order a light's colors are wired in: RGB, RBG, GRB, GBR, BRG or BGR."""
        self._m.set_color_order(dev_id, order)

    @_safe
    def color_test(self, dev_id, on):
        """Red, green, blue on one light while its Balance window is open (off: back as it was)."""
        self._m.color_test(dev_id, _flag(on))

    @_safe
    def color_test_step(self, dev_id):
        """Which color of the test the light shows right now: "red", "green", "blue" or "" (not running)."""
        return self._m.color_test_step(dev_id)

    @_safe
    def show_white(self, dev_id, on):
        """A plain white on one light while its Balance window is open (off: back as it was)."""
        self._m.show_white(dev_id, _flag(on))

    @_safe
    def forget(self, dev_id):
        self._m.forget(dev_id)

    @_safe
    def set_wled_segments(self, dev_id, on):
        """A WLED's segments as lights of their own (on), or the WLED as one light again (off). `dev_id` is the WLED's id."""
        on = _flag(on)
        if not isinstance(dev_id, str) or not (dev_id in self._m.devices or dev_id in self._m.hubs):
            raise ValueError("That light isn't there any more")
        self._m.set_wled_segments(dev_id, on)

    @_safe
    def resize_zone(self, dev_id, index, size):
        if not isinstance(dev_id, str) or dev_id not in self._m.openrgb.devices:
            raise ValueError("That light's zones can't be resized")
        self._m.resize_zone(dev_id, _number(index, 0, 1000, "The zone"), _number(size, 0, 100000, "The size"))

    @_safe
    def openrgb_restart(self, elevated):
        elevated = _flag(elevated)
        if not self._openrgb_busy.acquire(blocking=False):
            raise ValueError("OpenRGB is restarting: wait a moment")      # (a double click: it is stopped and started twice otherwise)
        self._app.config["openrgb"]["elevated"] = elevated
        self._app.config.save_soon()

        def go():
            try:
                self._m.openrgb.restart(elevated)
            finally:
                self._openrgb_busy.release()
        threading.Thread(target=go, daemon=True).start()

    @_safe
    def openrgb_install(self):
        """Download OpenRGB from its makers (the user pressed the button), then start it."""
        provider = self._m.openrgb
        elevated = bool(self._app.config["openrgb"].get("elevated"))
        installer.start(on_done=lambda: provider.restart(elevated))

    @_safe
    def steelseries_set(self, on, types):
        """Setup → PC lighting → SteelSeries: the switch, and which device types to light."""
        self._m.steelseries.set_options(_flag(on), types)

    @_safe
    def genre_ai_install(self):
        """Download the enhanced genre AI from its makers (the user pressed the button); the light
        show switches to it at its next look."""
        genre_install.start(on_done=self._m.engine.show.genre.reload)

    @_safe
    def genre_ai_remove(self):
        """Back to the built-in genre AI."""
        genre_install.remove(on_done=self._m.engine.show.genre.reload)

    @_safe
    def openrgb_stop(self):
        self._m.openrgb.kill()

    @_safe
    def set_openrgb_option(self, key, value):
        if key not in ("auto_launch", "path"):
            raise ValueError(f"Unknown OpenRGB option {key}")
        if key == "auto_launch":
            if value not in (True, False):
                raise ValueError("Choose on or off")
            value = bool(value)
        else:      # "" (let Glowstage find it) or where OpenRGB.exe is
            if not isinstance(value, str) or len(value) > 500 or "\x00" in value:
                raise ValueError("That isn't a place OpenRGB can be")
            value = value.strip()
        self._app.config["openrgb"][key] = value
        self._app.config.save_soon()

    @_safe
    def check_online(self):
        self._app.online.check_now()

    @_safe
    def online_check_state(self):
        """Setup → App, after "Check for updates": {looking, failed, version} (online.py)."""
        return self._app.online.check_state()

    @_safe
    def set_setting(self, key, value):
        if key == "autostart":
            winutil.set_autostart(_flag(value))
            return
        if not isinstance(key, str) or key not in self._app.config["settings"] or key in OWN_CALLS:
            raise ValueError(f"Unknown setting {str(key)[:40]}")
        if isinstance(DEFAULTS["settings"].get(key), bool):     # a switch: on or off (not "abc" or 40)
            if value not in (True, False):
                raise ValueError("Choose on or off")
            value = bool(value)
        if key in ("auto_game", "auto_video"):   # "", "screen", "screen_sound" or "preset:<name>"
            value = str(value or "")
            if value not in ("", "screen", "screen_sound") and not (value.startswith("preset:")
                                                    and value[7:] in self._app.manager.preset_names()):
                raise ValueError("Choose a look from the list")
        if key == "screen_display":   # "" (main), "auto" or a display's device name, e.g. \\.\DISPLAY2
            value = str(value or "")
            if value not in ("", "auto") and not re.fullmatch(r"\\\\\.\\DISPLAY\d{1,3}", value):
                raise ValueError("Choose a display from the list")
        if key in ("auto_call", "auto_live"):   # "" or "preset:<name>"
            value = str(value or "")
            if value and not (value.startswith("preset:") and value[7:] in self._app.manager.preset_names()):
                raise ValueError("Choose a look from the list")
        if key == "away_lights" and value not in SCOPES:
            raise ValueError("Choose what happens from the list")
        if key in idledim.KEYS:   # the time, which lights and how low (idledim.py)
            value = idledim.check(key, value)
        if key in battery.KEYS:   # on battery: the switch, how low, moving looks, the low-battery warning and its light (battery.py)
            value = battery.check(key, value)
            if key == "battery_low_light" and value and value not in self._m.devices:
                raise ValueError("Choose a light from the list")
        if key == "theme":   # "dark", "light" or "system": the window follows by itself, the title bar is set here
            if value not in winutil.THEMES:
                raise ValueError("Choose a look from the list")
            self._app.config["settings"][key] = value
            self._app.config.save_soon()
            winutil.set_frame_theme(value)
            return
        if key == "ui_zoom":   # 90, 100, 115, 130 or 150 percent: the window follows by itself
            value = winutil.parse_zoom(value)
            if value is None:
                raise ValueError("Choose a size from the list")
        if key == "glide":
            return self._app.manager.set_glide(str(value))
        if key == "white_leds":     # (value was checked above to be on or off)
            return self._app.manager.set_white_leds(bool(value))
        if key == "app_color_other":   # "icon" or "color"
            if value not in ("icon", "color"):
                raise ValueError("Choose from the list")
        if key == "app_color_pick":   # #rrggbb
            value = str(value or "").strip().lower()
            if not re.fullmatch(r"#[0-9a-f]{6}", value):
                raise ValueError("Choose a color from the list")
        if key in ("lock_keys", "signal_keys", "auto_update", "mic_mute_call", "volume_keys", "timer_keys", "hotkey_keys_glow", "game_keys", "attention", "attention_glow", "attention_full_screen", "newyear_countdown"):
            value = bool(value)
        if key == "attention_lights":   # "" (all), "group:<name>" or "light:<id>"
            value = attention.clean_lights(value, [g["name"] for g in self._m.my_groups()], self._m.devices)
        if key == "attention_glow_light":   # "" or the id of a light
            value = attention.clean_light(value, self._m.devices)
        if key == "attention_color":   # #rrggbb ("" is amber)
            value = attention.clean_color_setting(value)
        if key == "mic_mute_key":   # "" or a key of micmute.KEYS
            value = clean_mic_key(value)
        if key in signalkeys.DEFAULTS:   # "" or a key of signalkeys.KEYS that no other signal has
            value = signalkeys.check(key, value, self._app.config["settings"])
        if key == "mic_mute_light":   # "" or the id of a light
            value = clean_mic_light(value)
            if value and value not in self._m.devices:
                raise ValueError("Choose a light from the list")
        if key == "net_watch_light":   # "" or the id of a light
            value = clean_net_light(value)
            if value and value not in self._m.devices:
                raise ValueError("Choose a light from the list")
        if key == "rain_watch_light":   # "" or the id of a light
            value = clean_net_light(value)
            if value and value not in self._m.devices:
                raise ValueError("Choose a light from the list")
        if key == "air_watch_light":   # "" or the id of a light
            value = clean_net_light(value)
            if value and value not in self._m.devices:
                raise ValueError("Choose a light from the list")
        if key == "air_watch_from" and value not in ("moderate", "poor", "very_poor"):
            raise ValueError("Choose from the list")
        if key == "busy_light":   # "" or the id of a light
            value = clean_net_light(value)
            if value and value not in self._m.devices:
                raise ValueError("Choose a light from the list")
        if key == "mic_mute_color":   # "" (red) or #rrggbb
            value = clean_color(value)
        if key == "lock_keys_which":   # a list of "caps", "num" and "scroll"
            value = clean_which(value)
        if key == "game_keys_more":   # a list of the groups of gamekeys.MORE
            value = clean_more(value)
        if key in ("lock_keys_color", "volume_color", "game_keys_color"):   # "" (white) or #rrggbb
            value = clean_color(value)
        self._app.config["settings"][key] = value
        self._app.config.save_soon()
        if key in idledim.KEYS:
            self._m.idledim.changed()
        if key in battery.KEYS:
            self._m.battery.changed()
        if key.startswith("lock_keys"):
            self._m.locks.changed()
        if key.startswith("signal_keys") or key == "colorblind_signals":
            self._m.signalkeys.changed()      # (and the color-blind setting recolors the keys)
        if key.startswith("mic_mute"):
            self._m.micmute.changed()
        if key.startswith("busy_") or key == "colorblind_signals":
            self._m.busy.changed()      # (the color-blind setting recolors the light that shows it)
        if key.startswith("net_watch"):
            self._m.netwatch.changed()
        if key.startswith("rain_watch"):
            self._m.rainwatch.changed()
        if key.startswith("air_watch") or key == "colorblind_signals":
            self._m.airwatch.changed()      # (the color-blind setting recolors the light that shows it)
        if key.startswith("volume_"):
            self._m.volume.changed()
        if key == "newyear_countdown":
            self._m.newyear.set_enabled(bool(value))
        if key == "timer_keys":
            self._m.timerkeys.changed()
        if key.startswith("game_keys"):
            self._m.gamekeys.changed()
        if key in ("hotkey_keys_glow", "hotkeys"):
            self._m.hotkeyglow.changed()
        if key.startswith("attention"):
            self._m.attention.changed()
        if key == "hotkeys":
            self._app.hotkeys.set_enabled(bool(value))

    # ---- the keys for the hotkeys (Setup → Keyboard → Change keys; hotkeys.py) ----------------------

    def _hotkey_list(self):
        hk = self._app.hotkeys
        return {"enabled": bool(self._app.config["settings"].get("hotkeys")), "actions": hk.actions(),
                "presets": self._m.preset_names()}

    @_safe
    def get_hotkeys(self):
        """Every action with its key and whether another program has it, and the presets (for the
        picker that gives a preset a key of its own)."""
        return self._hotkey_list()

    @_safe
    def set_hotkey(self, action, key):
        """A new key for one action: refused with the reason when it can't be one (hotkeys.py)."""
        self._app.hotkeys.set_key(str(action), str(key))
        return self._hotkey_list()

    @_safe
    def clear_hotkey(self, action):
        self._app.hotkeys.clear_key(str(action))
        return self._hotkey_list()

    @_safe
    def add_preset_hotkey(self, name):
        self._app.hotkeys.add_preset(str(name))
        return self._hotkey_list()

    @_safe
    def remove_preset_hotkey(self, name):
        self._app.hotkeys.remove_preset(str(name))
        return self._hotkey_list()

    @_safe
    def reset_hotkeys(self):
        self._app.hotkeys.reset()
        return self._hotkey_list()

    @_safe
    def pause_hotkeys(self):
        """While the key dialog is open: Glowstage's own hotkeys would take the keys before the window sees them."""
        self._app.hotkeys.pause()

    @_safe
    def resume_hotkeys(self):
        self._app.hotkeys.resume()

    @_safe
    def list_displays(self):
        """The choices for what Screen sync follows (Color & effects): the main display, each other
        display by number and size, and "where the game or video is". `current` is the saved choice,
        `using` the name of the display being followed now, `note` says when the chosen one is gone."""
        setting = self._app.config["settings"].get("screen_display") or ""
        sampler, monitors = self._m.engine.screen, screen.list_monitors()
        if sampler.running() and sampler.choice.monitor:   # what it follows right now ("auto" holds a display a while)
            choice = sampler.choice
        else:
            choice = screen.choose(setting, monitors, screen.full_screen_device() if setting == "auto" else None)
        return screen.describe(setting, monitors, choice)

    @_safe
    def weather_search(self, text):
        """Weather outside: the towns that match a name, to pick from (Open-Meteo's geocoding; only the name is sent)."""
        return weather.search(text)

    @_safe
    def set_weather_place(self, place):
        """Weather outside: the town to follow ({name, lat, lon} from weather_search), or None for the middle of your country."""
        clean = weather.clean_place(place)
        if place and not clean:
            raise ValueError("Choose a town from the list")
        self._app.config["settings"]["weather_place"] = clean
        self._app.config.save_soon()
        return self._m.engine.weather.describe()

    @_safe
    def install_update(self):
        """Update now: download the new version, check it, put it in place and restart."""
        if not self._app.online.update():
            raise ValueError("There's no newer version")
        self._app.updater.start(show_window=True)

    @_safe
    def games_connect(self):
        """Game lighting: put the small file in CS2's cfg folder and start listening."""
        self._app.manager.games.connect()

    @_safe
    def games_disconnect(self):
        self._app.manager.games.disconnect()

    @_safe
    def games_dota_connect(self):
        """Game lighting: put the small file in Dota 2's cfg folder and start listening."""
        self._app.manager.games.connect_dota()

    @_safe
    def games_dota_disconnect(self):
        self._app.manager.games.disconnect_dota()

    @_safe
    def games_rl_connect(self):
        """Game lighting: switch Rocket League's Stats API on in its ini file and start listening."""
        self._app.manager.games.connect_rl()

    @_safe
    def games_rl_disconnect(self):
        self._app.manager.games.disconnect_rl()

    @_safe
    def games_elite(self, on):
        """Elite Dangerous: follow what the game writes into Saved Games while it runs (or not)."""
        self._app.manager.games.set_elite(_flag(on))

    @_safe
    def games_racing(self, on, forza_port, f1_port, outgauge_port=None, gt7_address=None):
        """Racing games: listen for what Forza, the F1 and DiRT games, BeamNG.drive and Live for Speed send to this PC (or not), and on which ports (and the address of a PlayStation for Gran Turismo 7, or "")."""
        self._app.manager.games.set_racing(_flag(on), forza_port, f1_port, outgauge_port, gt7_address)

    @_safe
    def games_lol(self, on):
        """League of Legends: switch asking the game's own live data on or off (nothing is installed)."""
        self._app.manager.games.set_lol(_flag(on))

    @_safe
    def games_wt(self, on, port=None, name=None):
        """War Thunder: ask the game's own server on this PC (or not), the port it answers on, and your in-game name."""
        self._app.manager.games.set_wt(_flag(on), port, name)

    @_safe
    def obs_set(self, on, port, when):
        """Setup → Automatic → OBS: connect to OBS on this PC (or not), the port of its WebSocket
        server, and whether a stream, a recording or either counts."""
        self._app.manager.obs.set_options(_flag(on), port, when)

    @_safe
    def obs_set_password(self, password):
        """OBS's password: kept protected for this Windows user, never given back to the window."""
        self._app.manager.obs.set_password(password)

    @_safe
    def obs_set_scenes(self, scenes):
        """Setup → Automatic → OBS: the look for each scene, {scene name: "preset:<name>" or ""}."""
        self._app.manager.set_obs_scenes(scenes)

    @_safe
    def obs_clear_password(self):
        self._app.manager.obs.clear_password()

    @_safe
    def mqtt_set(self, on, host, port, user, tls, base):
        """Setup → Home Assistant (MQTT): show the lights in Home Assistant through its MQTT broker (or stop), where
        the broker is, the username, TLS, and the base topic ("" = glowstage/<PC name>)."""
        self._app.manager.mqtt.set_options(_flag(on), host, port, user, _flag(tls), base)

    @_safe
    def mqtt_set_password(self, password):
        """The broker's password: kept protected for this Windows user, never given back to the window."""
        self._app.manager.mqtt.set_password(password)

    @_safe
    def mqtt_clear_password(self):
        self._app.manager.mqtt.clear_password()

    @_safe
    def mqtt_test(self):
        """The Test button: one connection to the broker with the settings as they are. {ok, text}."""
        return self._app.manager.mqtt.test()

    @_safe
    def razer_set(self, on, types):
        """Setup → PC lighting → Razer Synapse: take the Razer devices of these types through Synapse's
        Chroma SDK (or give them back to Synapse)."""
        self._app.manager.razer.set_options(_flag(on), types)

    @_safe
    def stop_automation(self):
        """"Put my lights back": undo the automatic look (game, video, music) now."""
        self._app.manager.automations.release()

    @_safe
    def restart_service(self):
        """Setup → App → "Restart Glowstage Service": one Windows approval, then the service is restarted. {state, text}
        with state "done", "cancelled" (the prompt got a No) or "failed"; the page reads the service's state at its next poll."""
        if not SETUP_INSTALLED:
            raise ValueError("Glowstage Service comes with the installed app.")
        done = winutil.restart_service()
        servicelink.forget()          # (look at the service again at the next poll)
        if done is None:
            return {"state": "cancelled", "text": "Cancelled: Glowstage Service wasn't restarted."}
        if not done:
            return {"state": "failed", "text": "Glowstage Service didn't restart. Try again, or restart it in Windows' Services app."}
        return {"state": "done", "text": "Glowstage Service restarted."}

    @_safe
    def restart_app(self):
        if not self._restarting:
            self._restart_soon()      # (answers the page first; the window closes a moment later)
