"""What's switched on: everything automatic that is on right now, in one list. Glowstage has a lot that
changes or paints the lights by itself, each switched on somewhere in Setup, and it is easy to forget what you
switched on and then wonder why the lights did something. Each item says in one line what it does with
your settings, and where its setting is, so the window can take you there.

An item is {"id", "title", "detail", "go"}, with "off": True when it can be switched off from the window, or
"stop": the word of the button when it is something that runs now and can be ended there (switch() below). `go` is where the window jumps to: the key of a Setup row (the same
keys Ctrl+K uses, data-find in setup.js), or "home:#button" / "presets:#button" / "page:show" for what runs
now and is stopped from its own page. The order: what runs right now, then what reacts to things (automatic
looks, pulses, signals), then what follows the clock, then connections.

The list only reads; only switch() changes anything, through the calls the Setup rows use. A setting that is missing or damaged (the file can be edited by hand) is the same as off:
nothing here raises, and one item that can't be worked out is left out, not the whole list."""

from __future__ import annotations

import datetime
import logging
import time

from . import clap, schedule_dates, sound_alerts
from .show import colors_source

log = logging.getLogger(__name__)

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
GAMES = (("cs2", "Counter-Strike 2", "game-cs2"), ("lol", "League of Legends", "game-lol"),
         ("dota", "Dota 2", "game-dota"), ("rl", "Rocket League", "game-rl"),
         ("elite", "Elite Dangerous", "game-elite"), ("wt", "War Thunder", "game-wt"),
         ("racing", "racing games", "game-racing"))
LOCK_KEYS = {"caps": "Caps Lock", "num": "Num Lock", "scroll": "Scroll Lock"}
MIC_KEYS = {"scroll": "Scroll Lock", "pause": "Pause", "esc": "Esc", "caps": "Caps Lock", "num": "Num Lock"}
REMINDERS = (("look", "look away"), ("stand", "stand up"), ("water", "drink water"))


# ---- small readers: whatever the file holds, these give something sensible -------------------------

def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _switch(value) -> bool:
    """A switch: True, or a group of settings that has "on": true."""
    return bool(value.get("on")) if isinstance(value, dict) else value is True


def _clock(ts) -> str:
    return datetime.datetime.fromtimestamp(float(ts)).strftime("%H:%M")


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _join(parts: list[str]) -> str:
    parts = [p for p in parts if p]
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0] if parts else ""


def _some(names: list[str], most: int = 3) -> str:
    """The first few names in words: "A, B, C and 2 more"."""
    more = len(names) - most
    return _join(names[:most] + ([f"{more} more"] if more > 0 else []))


def _look(value) -> str:
    """What an automatic look shows ("" when it is off)."""
    value = value if isinstance(value, str) else ""
    if value.startswith("preset:"):
        return value[7:]
    return {"screen": "Screen sync", "screen_sound": "Screen sync with sound", "show": "the light show"}.get(value, "")


def _light(manager, dev_id) -> str:
    dev = manager.devices.get(dev_id) if isinstance(dev_id, str) else None
    return str(dev.name) if dev is not None else "a light that isn't here"


def _lights(manager, value) -> str:
    """Which lights a "" / "group:<name>" / "light:<id>" setting means, in words."""
    value = value if isinstance(value, str) else ""
    if value.startswith("group:"):
        return f"the group {value[6:]}"
    return _light(manager, value[6:]) if value.startswith("light:") else "all lights"


def _describe(manager, name):
    part = getattr(manager, name, None)
    return part.describe() if part is not None else None


def item(id_: str, title: str, detail: str, go: str) -> dict:
    return {"id": id_, "title": title, "detail": detail, "go": go}


class Ctx:
    """What every item reads: the manager, its settings and the time."""

    def __init__(self, manager, now: datetime.datetime):
        self.m, self.now = manager, now
        self.s = _dict(manager.config.data.get("settings"))
        self.data = manager.config.data


# ---- what runs right now ---------------------------------------------------------------------------------

def countdown(c: Ctx):
    cd = _describe(c.m, "countdown")
    if cd and cd.get("items"):
        return item("countdown", "Countdown", _some([str(i.get("text", "")) for i in cd["items"]], 2) + ".", "home:#countdown")


def focus(c: Ctx):
    f = _describe(c.m, "focus")
    if f:
        return item("focus", "Focus timer", f"{f.get('label', '')}. {f.get('text', '')}".strip(), "home:#focus-timer")


def sleep_timer(c: Ctx):
    sl = _describe(c.m, "sleep")
    if sl:
        return item("sleep", "Sleep timer", f"Your lights fade out and switch off at {_clock(sl['until'])}.", "home:#sleep-timer")


def waking(c: Ctx):
    w = _describe(c.m, "wake")
    if w:
        return item("wake", "Waking you up", f"Your lights come up slowly until {_clock(w['until'])}.", "home:#home-notes")


def breathe(c: Ctx):
    b = _describe(c.m, "breathe")
    if b and b.get("phase") != "done":
        return item("breathe", "Breathe", str(b.get("text", "")), "home:#breathe")


def cycle(c: Ctx):
    cy = _describe(c.m, "cycle")
    if cy:
        names = _list(cy.get("names"))
        now = f" Now: {cy['now']}." if cy.get("now") else ""
        return item("cycle", "Presets in turn", f"{_plural(len(names), 'preset', 'presets')}, the next one every {cy.get('minutes')} minutes.{now}",
                    "presets:#take-turns")


def wallpaper(c: Ctx):
    if _describe(c.m, "wallpaper"):
        return item("wallpaper", "Following your wallpaper", "Your lights take the colors of your wallpaper.", "home:#home-notes")


def light_show(c: Ctx):
    if c.m.show_running():
        album = colors_source(c.s) == "album"
        return item("show", "Light show", "Your lights move to the music" + (", in the colors of the album cover." if album else "."), "page:show")


def paused(c: Ctx):
    until = c.m.automations.paused_until()
    if until:
        return item("paused", "Automatic looks are paused", f"Until {_clock(until)}. Games, calls, apps and the rest leave your lights alone until then.",
                    "home:#home-notes")


# ---- what reacts to things ---------------------------------------------------------------------------------

def games(c: Ctx):
    on = [(name, go) for key, name, go in GAMES if _switch(_dict(c.data.get("games")).get(key))]
    if on:
        return item("games", "Games play along", f"{_join([n for n, _ in on])}: your lights follow what happens in the game.", on[0][1])


def full_screen_look(key: str, title: str, when: str):
    def build(c: Ctx):
        look = _look(c.s.get(key))
        if look:
            return item(key, title, f"When {when}: {look}.", key)
    return build


def on_air(c: Ctx):
    look = _look(c.s.get("auto_live"))
    if look:
        how = {"stream": "you stream", "record": "you record"}.get(_dict(c.data.get("obs")).get("when"), "you stream or record")
        return item("auto_live", "On air in OBS", f"When {how}: {look}.", "auto_live")


def obs_scenes(c: Ctx):
    scenes = [str(k) for k, v in _dict(c.s.get("obs_scenes")).items() if _look(v)]
    if scenes:
        return item("obs_scenes", "A look per OBS scene", f"{_plural(len(scenes), 'scene has', 'scenes have')} its own look: {_some(scenes)}.", "obs-scenes")


def app_looks(c: Ctx):
    apps = [str(a.get("name") or a.get("exe") or "") for a in _list(c.data.get("app_looks")) if isinstance(a, dict) and _look(a.get("action"))]
    if apps:
        return item("app_looks", "A look while an app is open", f"{_plural(len(apps), 'app', 'apps')}: {_some(apps)}.", "app-looks")


def music(c: Ctx):
    if c.s.get("auto_show"):
        return item("auto_show", "When music plays", "The light show starts by itself.", "auto_show")


def stepping_away(c: Ctx):
    away = c.s.get("away_lights")
    if away in ("pc", "all"):
        return item("away_lights", "When you step away", "When the PC locks, its screen goes off or it sleeps, "
                    + ("the PC's lights" if away == "pc" else "all your lights") + " go off.", "away_lights")


def idle_dim(c: Ctx):
    s = c.m.idledim.settings
    if s["after"]:
        return item("idle_dim", "Dim when you're idle",
                    f"After {s['after']} minutes without the keyboard or mouse, {'all your lights' if s['lights'] == 'all' else 'the PC' + chr(39) + 's lights'} "
                    f"dim to {s['level']}% of their brightness, and come back when you touch a key or the mouse.", "idle_dim")


def on_battery(c: Ctx):
    b = c.m.battery
    if not b.present() or not (b.enabled() or b.low_at()):
        return None
    parts = []
    if b.enabled():
        level = "go off" if b.level() == 0 else f"dim to {b.level()}%"
        parts.append(f"While the laptop runs on battery, the PC's lights {level}" + (" and moving looks hold still" if b.pausing() else "")
                     + "; the charger brings everything back")
    if b.low_at():
        parts.append(f"{_light(c.m, b.light_id()) if b.light_id() else 'A PC light'} turns a dim amber when the battery is below {b.low_at()}%")
    text = "; ".join(parts)
    return item("battery", "Go easy on battery", text[0].upper() + text[1:] + ".", "battery")


def attention(c: Ctx):
    if c.s.get("attention"):
        text = f"A soft pulse on {_lights(c.m, c.s.get('attention_lights'))} when a program flashes its taskbar button"
        if c.s.get("attention_glow") and c.s.get("attention_glow_light"):
            text += f"; {_light(c.m, c.s['attention_glow_light'])} keeps a dim glow until you look"
        return item("attention", "Pulse when a program wants you", text + ".", "attention")


def sounds(c: Ctx):
    sa = _dict(c.s.get("sound_alerts"))
    if sa.get("on"):
        kinds = sound_alerts.kind_settings(sa.get("kinds"))
        names = [k.label.lower() for k in sound_alerts.KINDS if kinds[k.key]["on"]]
        text = f"{_some(names)} pulses on {_lights(c.m, sa.get('lights'))}." if names else "No sound is switched on to listen for."
        return item("sound_alerts", "Sounds as light", text[0].upper() + text[1:], "sound-alerts")


def clapping(c: Ctx):
    s = _dict(c.s.get("clap"))
    if s.get("on"):
        pick = clap.stored(s)["lights"]
        who = "all your lights" if pick == "all" else "the room's lights" if pick == "room" else _lights(c.m, pick)
        return item("clap", "Clap twice", f"Two claps switch {who} off when any are on, and on when all are off.", "clap")


def mic_mute(c: Ctx):
    key, light = c.s.get("mic_mute_key"), c.s.get("mic_mute_light")
    where = [f"the {MIC_KEYS[key]} key" if isinstance(key, str) and key in MIC_KEYS else "", _light(c.m, light) if light else ""]
    if any(where):
        text = f"{_join(where)} show{'' if all(where) else 's'} when the microphone is muted" + (", while a program uses it" if c.s.get("mic_mute_call") else "")
        return item("mic_mute", "Muted microphone", text[0].upper() + text[1:] + ".", "mic-mute")


def busy_light(c: Ctx):
    """The busy light (busy.py): when a light is chosen for it, and while you are busy, or the call option is on."""
    b = getattr(c.m, "busy", None)
    light = c.s.get("busy_light")
    if b is None or not isinstance(light, str) or light not in c.m.devices:
        return None
    d = b.describe()
    name = _light(c.m, light)
    parts = []
    if d["state"] == "busy":
        parts.append(f"{d['text']}: {name} is red")
    elif d["state"] == "free" and c.s.get("busy_free"):
        parts.append(f"You're free: {name} is a soft green")
    if c.s.get("busy_call"):
        parts.append(f"{name} turns red while you're on a call (a camera or microphone in use)")
    if parts:
        text = ". ".join(parts) + "."
        return item("busy", "Busy light", text, "busy")


def internet_down(c: Ctx):
    if c.s.get("net_watch"):
        return item("net_watch", "Internet is down", f"{_light(c.m, c.s.get('net_watch_light'))} turns a dim warning color while the PC has no internet.",
                    "net-watch")


def rain_on_the_way(c: Ctx):
    if c.s.get("rain_watch"):
        return item("rain_watch", "Rain on the way", f"{_light(c.m, c.s.get('rain_watch_light'))} turns a soft blue while rain is expected in the next 30 minutes.",
                    "rain-watch")


def poor_air(c: Ctx):
    if c.s.get("air_watch"):
        return item("air_watch", "Poor air outside", f"{_light(c.m, c.s.get('air_watch_light'))} takes a soft color while the air outside is poor.",
                    "air-watch")


def lock_keys(c: Ctx):
    if c.s.get("lock_keys"):
        which = [LOCK_KEYS[w] for w in _list(c.s.get("lock_keys_which")) if w in LOCK_KEYS]
        return item("lock_keys", "Lock keys on the keyboard", f"{_join(which) or 'No key'} shows on your keyboard.", "lock-keys")


def volume_keys(c: Ctx):
    if c.s.get("volume_keys"):
        return item("volume_keys", "Volume on the number keys", "The number keys show the volume for a moment when it changes.", "volume-keys")


def timer_keys(c: Ctx):
    if c.s.get("timer_keys"):
        return item("timer_keys", "Timers on the F-keys", "The F-keys show how much of the focus or sleep timer is left.", "timer-keys")


def game_keys(c: Ctx):
    if c.s.get("game_keys"):
        return item("game_keys", "Game keys glow", "W, A, S and D glow on your keyboard while a game is on.", "game-keys")


def hotkey_glow(c: Ctx):
    if c.s.get("hotkey_keys_glow"):
        return item("hotkey_glow", "Hotkeys glow", "The keys with a Glowstage hotkey light up while you hold the hotkeys' modifiers.", "hotkey-glow")


# ---- what follows the clock ----------------------------------------------------------------------------------

def _action_text(s: dict, presets=None) -> str:
    """What a schedule does, in a few words: "Cozy", "Late night over 30 minutes", "Wake-up, then Focus",
    "Fade off", "Room lights off". `presets`: the names there are; a wake-up's preset that is gone is not named."""
    action = str(s.get("action", ""))
    if action.startswith("preset:"):
        over = s.get("over")
        return action[7:] + (f" over {over} minutes" if isinstance(over, int) and not isinstance(over, bool) and over > 0 else "")
    if action.startswith("wake:"):
        then = s.get("then")
        return "Wake-up" + (f", then {then}" if isinstance(then, str) and then and (presets is None or then in presets) else "")
    if action.startswith("sleep:"):
        return "Fade off"
    if action in ("on", "off"):
        lights = str(s.get("lights", "all"))
        if lights == "all":
            return "All " + action
        who = {"pc": "PC lights", "room": "Room lights"}.get(lights)
        if who:
            return f"{who} {action}"
        if lights.startswith("group:"):
            return f"{lights[6:]} lights {action}"
        return ""
    return {"show": "Light show"}.get(action, "")


def _outlook(manager, now: datetime.datetime):
    """What the schedules do next: (the next one that will really run, the ones whose next moment you
    skipped). Each is (datetime, schedule); a skipped one's moment is left out of the first, so "Next"
    is never something that won't happen."""
    best, skipped = None, []
    for s in _list(manager.config.data.get("schedules")):
        try:
            if not isinstance(s, dict) or s.get("enabled", True) is False or manager.schedule_does_nothing(s):
                continue
            coming = []
            for moment in manager.schedule_moments(s, now, started=True):
                coming.append(moment)
                if len(coming) == 2:
                    break
            if coming and s.get("skip") == coming[0][0].isoformat():
                skipped.append((coming[0][2], s))
                coming = coming[1:]
            if coming and (best is None or coming[0][2] < best[0]):
                best = (coming[0][2], s)
        except Exception:       # (one damaged entry: skipped, like the scheduler does)
            continue
    return best, sorted(skipped, key=lambda x: x[0])


def next_schedule(manager, now: datetime.datetime):
    """When the next schedule that will really run happens (a week ahead at most, a date entry a year)
    and which: (datetime, schedule) or None. An entry whose next moment you skipped counts from its
    moment after that."""
    return _outlook(manager, now)[0]


def _when(at: datetime.datetime, now: datetime.datetime) -> str:
    days = (at.date() - now.date()).days
    return f"{at:%H:%M}" + ("" if days == 0 else " tomorrow" if days == 1 else f" on {DAYS[at.weekday()]}")


def _schedules(c: Ctx) -> list[dict]:
    return [s for s in _list(c.data.get("schedules")) if isinstance(s, dict) and s.get("enabled", True) is not False]


def _skippable(s: dict) -> bool:
    """An entry the window can skip the next moment of: not one for a single date (skipping that is pausing it)."""
    return not schedule_dates.once_day(str(s.get("date") or ""))


def schedules(c: Ctx):
    mine = _schedules(c)
    if mine:
        text = _plural(len(mine), "schedule", "schedules") + "."
        nxt, skipped = _outlook(c.m, c.now)
        label = ""
        names = {p.get("name") for p in _list(c.data.get("presets")) if isinstance(p, dict)}
        if nxt and _action_text(nxt[1], names):
            label = f"{_action_text(nxt[1], names)} at {_when(nxt[0], c.now)}"
            text += f" Next: {label}."
        # (the skipped one says "today" too: next to a "Next" that is tomorrow, a bare time would read as the same day)
        named = [f"{_action_text(s, names)} at {_when(at, c.now)}" + (" today" if at.date() == c.now.date() else "") for at, s in skipped if _action_text(s, names)]
        if named:
            text += f" Skipping {named[0]}" + (f" (and {len(named) - 1} more)" if len(named) > 1 else "") + "."
        got = item("schedules", "Schedules", text, "schedules")
        # (a wake-up that has begun is still "Next" until its time, but it can't be skipped any more: the button would skip tomorrow's)
        if label and _skippable(nxt[1]) and next((at for _d, _start, at in c.m.schedule_moments(nxt[1], c.now)), None) == nxt[0]:
            # (a button next to Change: skip just that one)
            items = _list(c.data.get("schedules"))
            at = next((i for i, x in enumerate(items) if x is nxt[1]), None)
            if at is not None:
                got["skip"] = {"index": at, "entry": dict(nxt[1]), "label": label}
        return got


def wake_up(c: Ctx):
    wakes = [s for s in _schedules(c) if str(s.get("action", "")).startswith("wake:")]
    if wakes:
        s = wakes[0]
        names = {p.get("name") for p in _list(c.data.get("presets")) if isinstance(p, dict)}
        then = _action_text(s, names)[len("Wake-up"):]        # (", then Focus", or nothing)
        late = c.m.schedule_leeway(s)     # (a leeway: ready at that time or up to that much later, a minute picked each day)
        ready = f"{s.get('time')} or up to {late} minutes later" if late else f"{s.get('time')}"
        return item("wake_up", "Wake up slowly", f"Your lights come up over {str(s['action'])[5:]} minutes, ready at {ready}{then}"
                    + (f" (and {len(wakes) - 1} more)" if len(wakes) > 1 else "") + ".", "schedules")


def night_limit(c: Ctx):
    if _switch(c.s.get("night_limit")):
        n = c.m.night.settings
        text = f"From {n['from']} to {n['to']} no light goes above {n['max']}%."
        try:
            if float(c.s.get("night_skip_until") or 0) > time.time():
                text += " Skipped tonight."
        except (TypeError, ValueError):
            pass
        return item("night_limit", "Night limit", text, "night-limit")


def quiet_hours(c: Ctx):
    if _switch(c.s.get("quiet_hours")):
        start, end = c.m.quiet.hours()
        return item("quiet_hours", "Quiet hours", f"From {start} to {end} nothing flashes your lights by itself.", "quiet-hours")


def ok_to_wake(c: Ctx):
    if _switch(c.s.get("ok_to_wake")):
        ok = c.m.oktowake.settings
        lamp = _light(c.m, ok["light"]) if ok.get("light") else "Your lamp"
        return item("ok_to_wake", "OK to wake", f"{lamp} is amber from {ok['bed']} until {ok['wake']}, then it shows you can get up.", "ok-to-wake")


def break_reminders(c: Ctx):
    r = c.m.reminders.settings
    on = [(words, _dict(r.get(key)).get("every")) for key, words in REMINDERS if _dict(r.get(key)).get("on")]
    if on:
        text = _join([f"{words} every {every} minutes" for words, every in on])
        return item("break_reminders", "Break reminders", f"{text[0].upper() + text[1:]}, on {_lights(c.m, r.get('lights'))}.", "break-reminders")


def presence(c: Ctx):
    if _switch(c.s.get("presence")):
        p = c.m.presence.settings
        start = "sunset" if p.get("when") == "sunset" else p.get("at")
        return item("presence", "While you're away", f"Lights come on around {start} and go off around {p.get('off')}, so it looks like someone's home.",
                    "presence")


def new_year(c: Ctx):
    if c.s.get("newyear_countdown"):
        return item("newyear", "New year countdown",
                    str(c.m.newyear.describe(c.now).get("text") or "On New Year's Eve your lights count down to midnight."), "newyear")


# ---- connections ----------------------------------------------------------------------------------------------

def phone(c: Ctx):
    if _switch(c.data.get("remote")):
        return item("remote", "Phone remote", "Your phone can control your lights on this network.", "phone")


def home_assistant(c: Ctx):
    mqtt = _dict(c.data.get("mqtt"))
    if mqtt.get("on"):
        host = mqtt.get("host") if isinstance(mqtt.get("host"), str) and mqtt.get("host") else "your broker"
        return item("mqtt", "Home Assistant (MQTT)", f"Your lights, presets and signals show up in Home Assistant through {host}.", "mqtt")


def hotkeys(c: Ctx):
    if c.s.get("hotkeys"):
        return item("hotkeys", "Hotkeys", "Keys work from any program, also in a game.", "hotkeys")


def updates(c: Ctx):
    if c.s.get("auto_update"):
        return item("auto_update", "Automatic updates", "New versions install by themselves when nobody is using the PC.", "auto-update")


# The order of the list.
ITEMS = (countdown, focus, sleep_timer, waking, breathe, cycle, wallpaper, light_show, paused,
         games, full_screen_look("auto_game", "A game in full screen", "a game is full screen"),
         full_screen_look("auto_video", "A video in full screen", "a video is full screen"),
         full_screen_look("auto_call", "A call", "your camera or microphone is on"),
         on_air, obs_scenes, app_looks, music, stepping_away, idle_dim, on_battery, attention, sounds, clapping, mic_mute, busy_light, internet_down, rain_on_the_way, poor_air, lock_keys,
         volume_keys, timer_keys, game_keys, hotkey_glow,
         schedules, wake_up, night_limit, quiet_hours, ok_to_wake, break_reminders, presence, new_year,
         phone, home_assistant, hotkeys, updates)


# ---- switching one off from the window, and back ----------------------------------------------------------------

# What runs now and can be ended: id -> (the word on the button, the call the page itself makes).
STOPS = {"countdown": ("Stop", "stop_countdown"), "focus": ("Stop", "stop_focus"), "sleep": ("Stop", "cancel_sleep_timer"),
         "wake": ("Stop", "cancel_wake"), "breathe": ("Stop", "stop_breathe"), "cycle": ("Stop", "stop_cycle"),
         "wallpaper": ("Stop", "stop_wallpaper_follow"), "show": ("Stop", None), "paused": ("Resume", "resume_automatic")}

# A switch or a choice in the settings: id -> {setting: its value when off}. All go through set_setting.
SETTINGS = {
    "auto_game": {"auto_game": ""}, "auto_video": {"auto_video": ""}, "auto_call": {"auto_call": ""}, "auto_live": {"auto_live": ""},
    "auto_show": {"auto_show": False}, "away_lights": {"away_lights": ""}, "idle_dim": {"idle_dim": 0},
    "battery": {"battery_ease": False, "battery_low": 0}, "attention": {"attention": False},
    "mic_mute": {"mic_mute_key": "", "mic_mute_light": ""}, "busy": {"busy_light": ""}, "net_watch": {"net_watch": False},
    "rain_watch": {"rain_watch": False}, "air_watch": {"air_watch": False}, "lock_keys": {"lock_keys": False},
    "volume_keys": {"volume_keys": False}, "timer_keys": {"timer_keys": False}, "game_keys": {"game_keys": False},
    "hotkey_glow": {"hotkey_keys_glow": False}, "newyear": {"newyear_countdown": False}, "hotkeys": {"hotkeys": False},
    "auto_update": {"auto_update": False},
}


def _night(api, c: Ctx, on: bool):
    n = c.m.night.settings
    return api.set_night_limit(on, n["from"], n["to"], n["max"])


def _quiet(api, c: Ctx, on: bool):
    q = c.m.quiet.settings
    return api.set_quiet_hours(on, q["from"], q["to"], q["baby"], q["scripts"], q["same_as_night"])


def _ok_to_wake(api, c: Ctx, on: bool):
    o = c.m.oktowake.settings
    return api.set_ok_to_wake(on, o["light"], o["bed"], o["wake"], o["days"], o["dim"], o["minutes"])


def _presence(api, c: Ctx, on: bool):
    if not on:
        return api.stop_presence()
    p = c.m.presence.settings
    return api.set_presence(True, p["lights"], p["groups"], p["when"], p["at"], p["off"])


# A part with a switch of its own: the rest of what you chose stays in the settings, so on needs no memory.
PARTS = {"night_limit": _night, "quiet_hours": _quiet, "ok_to_wake": _ok_to_wake, "presence": _presence,
         "sound_alerts": lambda api, c, on: api.set_sound_alerts({"on": on}),
         "clap": lambda api, c, on: api.set_clap({"on": on})}

# Lists: switching off switches every entry off and deletes none; on switches the same ones on again.
LISTS = ("schedules", "wake_up", "break_reminders")

# (Not here, so their row keeps only the way to the setting: games, where switching off CS2, Dota 2 or Rocket League
# changes a file in the game's folder; OBS scenes and app looks, whose entries have no switch of their own and would
# have to be deleted; the phone remote and Home Assistant, which are connections.)


def _can_switch(c: Ctx, id_: str) -> bool:
    if id_ == "ok_to_wake":      # (its setting is refused as a whole while the lamp is gone)
        light = c.m.oktowake.settings.get("light")
        return not light or light in c.m.devices
    return id_ in SETTINGS or id_ in PARTS or id_ in LISTS


def _done(answer) -> None:
    if isinstance(answer, dict) and answer.get("ok") is False:
        raise ValueError(str(answer.get("error") or CANT))


CANT = "That can't be switched off here. Open its setting."
FORGOTTEN = "Glowstage doesn't remember what it was. Choose it again in its setting."


def _entry_key(s: dict) -> str:
    """One schedule entry, apart from whether it is on."""
    return repr(sorted((str(k), repr(v)) for k, v in s.items() if k not in ("enabled", "skip", "ran")))


def _switch_schedules(c: Ctx, id_: str, on: bool, memory: dict) -> None:
    wake = lambda s: str(s.get("action", "")).startswith("wake:")
    if on:
        # (the wake-up may have been switched off along with all the schedules)
        left = list(memory.get(id_) or ([k for k in memory.get("schedules", []) if k.startswith("wake ")] if id_ == "wake_up" else []))
        if not left:
            raise ValueError(FORGOTTEN)
        for s in _list(c.data.get("schedules")):
            if isinstance(s, dict) and s.get("enabled", True) is False:
                key = ("wake " if wake(s) else "") + _entry_key(s)
                if key in left:
                    left.remove(key)
                    s["enabled"] = True
        memory.pop(id_, None)
    else:
        mine = [s for s in _schedules(c) if id_ == "schedules" or wake(s)]
        if not mine:
            return
        memory[id_] = [("wake " if wake(s) else "") + _entry_key(s) for s in mine]
        for s in mine:
            s["enabled"] = False
    c.m.config.save_soon()
    c.m._changed()


def _switch_reminders(api, c: Ctx, on: bool, memory: dict) -> None:
    r = c.m.reminders.settings
    if on and not memory.get("break_reminders"):
        raise ValueError(FORGOTTEN)
    now = [key for key, _words in REMINDERS if _dict(r.get(key)).get("on")]
    if not on and not now:
        return
    wanted = set(now) | set(memory["break_reminders"]) if on else set()
    kinds = [{"on": key in wanted, "every": _dict(r.get(key)).get("every")} for key, _words in REMINDERS]
    _done(api.set_break_reminders(*kinds, r.get("lights")))
    if on:
        memory.pop("break_reminders", None)
    else:
        memory["break_reminders"] = now


def _switch_settings(api, c: Ctx, id_: str, on: bool, memory: dict) -> None:
    off = SETTINGS[id_]
    now = {key: c.s.get(key, value) for key, value in off.items()}
    is_off = all(now[key] == value for key, value in off.items())
    if not on:
        if is_off:
            return
        values = off
    else:
        if not is_off:          # (already on again, perhaps with another choice: that one stays)
            memory.pop(id_, None)
            return
        values = memory.get(id_)
        if values is None:
            if not all(value is False for value in off.values()) or len(off) > 1:
                raise ValueError(FORGOTTEN)
            values = {key: True for key in off}
    for key, value in values.items():
        if value != now[key]:
            _done(api.set_setting(key, value))
    if on:
        memory.pop(id_, None)
    else:
        memory[id_] = now


def switch(manager, api, memory: dict, id_: str, on: bool, now: datetime.datetime | None = None) -> None:
    """Switch off (or back on) what the item `id_` of the list stands for, with the calls the window uses
    for it (`api`). `memory` keeps what it was, so that on gives it back. ValueError with a message for the
    person when it can't be done; nothing else is raised."""
    try:
        c = Ctx(manager, now or datetime.datetime.now())
        if id_ in STOPS:
            if on:
                raise ValueError("That can't be started again from here.")
            call = STOPS[id_][1]
            if call:
                _done(getattr(api, call)())
            else:                # (the light show: its lights go back to a plain color, as its own button does)
                ids = [i for i, st in list(manager.states.items())
                       if i in manager.devices and st.mode == "effect" and st.effect == "music_show" and i not in manager.locked_ids()]
                if ids:
                    _done(api.update(ids, {"mode": "color"}, True))
        elif not _can_switch(c, id_):
            raise ValueError(CANT)
        elif id_ in PARTS:
            _done(PARTS[id_](api, c, on))
        elif id_ == "break_reminders":
            _switch_reminders(api, c, on, memory)
        elif id_ in LISTS:
            _switch_schedules(c, id_, on, memory)
        else:
            _switch_settings(api, c, id_, on, memory)
    except ValueError:
        raise
    except Exception:
        log.exception("What's switched on: switching %s failed", id_)
        raise ValueError("That didn't work. Open its setting instead.") from None


def automatic_overview(manager, now: datetime.datetime | None = None) -> list[dict]:
    """Everything automatic that is on now, in the order above ([] when nothing is)."""
    try:
        c = Ctx(manager, now or datetime.datetime.now())
    except Exception:
        log.exception("What's switched on: the settings can't be read")
        return []
    out = []
    for build in ITEMS:
        try:
            got = build(c)
        except Exception:       # (one item that can't be worked out: left out, the rest still show)
            log.exception("What's switched on: %s failed", getattr(build, "__name__", "an item"))
            continue
        if got:
            try:
                if got["id"] in STOPS:
                    got["stop"] = STOPS[got["id"]][0]
                elif _can_switch(c, got["id"]):
                    got["off"] = True
            except Exception:       # (no switch then: the row keeps the way to its setting)
                log.exception("What's switched on: no switch for %s", got["id"])
            out.append(got)
    return out
