"""Check my setup (Setup → App): a handful of quick looks at the things that most often are why
"it doesn't work", each with a mark, one plain sentence and, where there is one, what to do.

Each check is a small function over the app's state that changes nothing by itself. Whatever
reaches outside the app (the network, the sound, the displays, the clock) comes in through
`Probes`, so the tests hand in fakes. The checks run side by side on their own threads under one
time limit: one that is slow becomes "couldn't check" instead of holding up the rest, and the
window shows each result as it arrives.

What can be done with one press is named in `ACTIONS` (the window asks for it by name, api.py
does it); what only the person can do (a Windows setting) is a sentence in `tip`.
Never a key or a password in a result: the phone remote's address is shown without its key.
"""

from __future__ import annotations

import datetime
import ipaddress
import json
import logging
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import backups, diagnostics, remote, screen
from .devices.registry import drivers
from .paths import VERSION

log = logging.getLogger(__name__)

LIMIT = 5.0                      # seconds for the whole run
STALE_UPDATES = 7 * 86400        # seconds without a successful look for a new version before "Updates" says so
OK, WARN, BAD, UNKNOWN = "ok", "warn", "bad", "unknown"
PENDING = "pending"              # (only in the state the window polls: not decided yet)
WORDS = {OK: "OK", WARN: "Look at", BAD: "Problem", UNKNOWN: "Couldn't check", PENDING: "Checking"}

# What a button can do. Each is something Setup has a button for already.
ACTIONS = ("start_openrgb", "admin_openrgb", "search", "check_updates", "open_releases",
           "game_cs2", "game_dota", "game_rl")

# The same words as Home's notes for lights that don't answer (OFFLINE_TIPS in app.js; a test keeps them equal).
OFFLINE_TIPS = {
    "wled": "Check it has power and is on the same Wi-Fi. If its address changed, Find new lights in Setup finds it again.",
    "nanoleaf": "Check it has power. If it was reset, pair it again in Setup.",
    "openrgb": "OpenRGB may have stopped: restart it in Setup → PC lighting.",
    "steelseries": "Check that SteelSeries GG is running. Glowstage connects to it by itself.",
    "hue": "Check the bridge has power and is on your network.",
    "asrock_gpu": "Unplug and plug it back in, or restart Glowstage.",
    "qmk": "Unplug and plug it back in, or restart Glowstage.",
    "razer": "Start Razer Synapse (with Chroma Connect), or tick only the Razer devices you have in Setup → Razer devices.",
}
DEFAULT_TIP = "Check it has power and is on your network."

# For a light that keeps dropping off and coming back (drops.py): what helps for its kind. Every network light
# gets "a fixed address in your router" (its address changing is the most common reason). The same words as
# Home's dialog (DROP_TIPS in app.js; a test keeps them equal). "network" is for any other network light.
FIXED_ADDRESS = "give it a fixed address in your router (a DHCP reservation)"
SIGNAL_TIP = f"Check the Wi-Fi signal where it sits: move it or your router closer. Also {FIXED_ADDRESS}."
USB_TIP = "Try another USB port on the PC, one on the PC itself and not on a hub."
DROP_TIPS = {
    "wled": f"Switch off WiFi sleep in its WiFi settings, keep it on 2.4 GHz and near the router, and {FIXED_ADDRESS}.",
    "hue": "Put the Hue bridge on a network cable instead of Wi-Fi, and check its Zigbee channel doesn't clash with your Wi-Fi channel. "
           "Also give the bridge a fixed address in your router (a DHCP reservation).",
    "govee": SIGNAL_TIP, "lifx": SIGNAL_TIP, "wiz": SIGNAL_TIP, "yeelight": SIGNAL_TIP, "shelly": SIGNAL_TIP,
    "twinkly": SIGNAL_TIP, "magichome": SIGNAL_TIP,
    "openrgb": USB_TIP + " Check that OpenRGB keeps running.",
    "qmk": USB_TIP, "razer": USB_TIP, "steelseries": USB_TIP,
    "asrock_gpu": "Restart Glowstage. If it keeps happening, restart your PC.",
    "network": SIGNAL_TIP,
}

RAM_TIP_ADMIN = "Memory (RAM) and some motherboard lighting only appear when OpenRGB runs as administrator."
RAM_TIP_PAWNIO = "Memory (RAM) lighting needs the PawnIO driver (pawnio.eu) and OpenRGB running as administrator."
PUBLIC_TIP = "Your network is set to Public, so phones may not reach Glowstage. Set it to Private in Windows Settings → Network & internet (open your connection and choose Private network). Glowstage never changes that for you."


def offline_tip(kind: str) -> str:
    if kind in OFFLINE_TIPS:
        return OFFLINE_TIPS[kind]
    driver = drivers().get(kind)
    return OFFLINE_TIPS["hue"] if driver is not None and driver.hub else DEFAULT_TIP


def drop_tip(kind: str) -> str:
    """What helps a light of this kind that keeps dropping off."""
    return DROP_TIPS.get(kind) or DROP_TIPS["network"]


@dataclass
class Result:
    id: str
    title: str
    level: str
    text: str
    details: list[str] = field(default_factory=list)    # one line each (the lights that don't answer)
    action: dict | None = None                          # {"do": one of ACTIONS, "label": "Start OpenRGB"}
    tip: str = ""                                       # what only the person can do

    def as_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "level": self.level, "word": WORDS[self.level], "text": self.text,
                "details": list(self.details), "action": self.action, "tip": self.tip}


def act(do: str, label: str) -> dict:
    return {"do": do, "label": label}


# ---- what comes from outside the app ---------------------------------------------------------

def network_category(ip: str) -> str:
    """"Public", "Private" or "DomainAuthenticated" for the connection that has this address ("" when
    Windows won't say). One quick PowerShell call with its own time limit; it changes nothing."""
    try:
        ipaddress.ip_address(ip)         # (it goes into the command: only ever an address)
    except ValueError:
        return ""
    script = (f"$i=(Get-NetIPAddress -IPAddress '{ip}' -ErrorAction Stop | Select-Object -First 1).InterfaceIndex;"
              "(Get-NetConnectionProfile -InterfaceIndex $i -ErrorAction Stop | Select-Object -First 1).NetworkCategory")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    word = out.strip().splitlines()[-1].strip() if out.strip() else ""
    return word if word in ("Public", "Private", "DomainAuthenticated") else ""


@dataclass
class Probes:
    lan_ip: Callable[[], str] = remote.lan_ip
    network_category: Callable[[str], str] = network_category
    monitors: Callable[[], list] = screen.list_monitors
    audio: Callable[[], dict] | None = None      # None: the app's own analyzer
    now: Callable[[], float] = time.time


# ---- small words -----------------------------------------------------------------------------

def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def ago(then: float, now: float) -> str:
    seconds = max(0, int(now - then))
    if seconds < 90:
        return "a moment ago" if seconds < 10 else f"{seconds} seconds ago"
    if seconds < 3600 * 2:
        return f"{seconds // 60} minutes ago"
    if seconds < 86400 * 2:
        return f"{seconds // 3600} hours ago"
    return f"{seconds // 86400} days ago"


def day(then: float, now: float) -> str:
    """"today at 14:03", "yesterday at 09:10" or "27 November"."""
    a, b = datetime.datetime.fromtimestamp(then), datetime.datetime.fromtimestamp(now)
    gap = (b.date() - a.date()).days
    if gap == 0:
        return f"today at {a:%H:%M}"
    if gap == 1:
        return f"yesterday at {a:%H:%M}"
    return f"{a.day} {a:%B %Y}" if a.year != b.year else f"{a.day} {a:%B}"


def size(n: int) -> str:
    return f"{n} bytes" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


# ---- the checks ------------------------------------------------------------------------------

def check_lights(app, p: Probes) -> Result:
    hidden = set(app.config["hidden"])
    devices = [d.describe() for d in list(app.manager.devices.values()) if d.id not in hidden]
    waiting = [d for d in devices if not d["online"] and d.get("paired") is False]
    gone = [d for d in devices if not d["online"] and d.get("paired") is not False]
    answering = len(devices) - len(gone) - len(waiting)
    if not devices:
        return Result("lights", "Lights", WARN, "No lights found yet.", action=act("search", "Find new lights"),
                      tip="Most lights show up on their own. If yours doesn't, add it by its address in Setup.")
    details = [f"{d['name']}: {d['error'] + '. ' if d['error'] else ''}{offline_tip(d['kind'])}" for d in gone]
    details += [f"{d['name']}: it's waiting to be paired. Press Pair on its tile or in Setup." for d in waiting]
    found = f"{count(len(devices), 'light')} found"
    if not details:
        return Result("lights", "Lights", OK, f"{found}, {'all answering' if len(devices) > 1 else 'answering'}.")
    level = BAD if answering == 0 and gone else WARN
    return Result("lights", "Lights", level, f"{found}, {answering} answering.", details,
                  act("search", "Find new lights") if any(d["kind"] in drivers() for d in gone) else None)


def check_drops(app, p: Probes) -> list[Result] | None:
    """A light that stopped answering 3 times or more in the last 24 hours (and came back each time)
    gets a row of its own: it looks fine now, but it is why a show stutters or a schedule was missed."""
    drops = getattr(app.manager, "drops", None)
    if drops is None:
        return None
    hidden = set(app.config["hidden"])
    now = p.now()
    out: list[Result] = []
    for dev in list(app.manager.devices.values()):
        t = None if dev.id in hidden else drops.trouble(dev.id)
        if not t:
            continue
        when = day(t["last"], now).replace("today at", "at")        # ("last at 21:14", "last yesterday at 21:14")
        span = "today" if t["today"] else "in the last 24 hours"
        out.append(Result(f"drops_{dev.id}", f"Connection: {dev.name}", WARN,
                          f"{dev.name} lost its connection {t['count']} times {span} (last {when}).",
                          tip=drop_tip(dev.kind)))
    return out or None


def check_openrgb(app, p: Probes) -> Result:
    m = app.manager
    o = m.openrgb.describe()
    status, path = o.get("status"), o.get("path")
    found = sum(1 for d in list(m.devices.values()) if d.kind == "openrgb")
    title = "OpenRGB"
    if status == "connected":
        if found:
            return Result("openrgb", title, OK, f"OpenRGB is running and found {count(found, 'device')} in your PC.")
        tip = RAM_TIP_ADMIN if o.get("pawnio") else RAM_TIP_PAWNIO
        return Result("openrgb", title, WARN, "OpenRGB is running but hasn't found any devices.",
                      tip="Run OpenRGB as administrator: some lighting only shows up that way. " + tip,
                      action=None if o.get("elevated") else act("admin_openrgb", "Restart as administrator"))
    if not path:
        return Result("openrgb", title, OK, "OpenRGB isn't installed. You only need it for the RGB inside your PC.",
                      tip="Install it in Setup → PC lighting if you want that.")
    if status in ("launching", "starting"):       # ("starting": Glowstage itself has only just begun and hasn't looked yet)
        return Result("openrgb", title, WARN, "OpenRGB is starting. Check again in a moment.")
    if status == "asking":
        return Result("openrgb", title, WARN, o.get("message") or "Windows asks whether OpenRGB may start as administrator.")
    why = o.get("message") or "OpenRGB isn't running."
    return Result("openrgb", title, BAD, why if status == "error" else "OpenRGB isn't running, so the lights in your PC can't be reached.",
                  action=act("start_openrgb", "Start OpenRGB"))


def check_network(app, p: Probes) -> Result:
    title = "Network lights"
    ip = p.lan_ip()
    if not ip:
        return Result("network", title, BAD, "This PC isn't on a network, so Glowstage can't find lights on it.",
                      tip="Connect to your Wi-Fi or a network cable, then press Find new lights.", action=act("search", "Find new lights"))
    try:
        link_local = ipaddress.ip_address(ip).is_link_local
    except ValueError:
        link_local = False
    if link_local:          # (169.254.x.x: Windows made it up because the router gave none, so no light on the network can be reached)
        return Result("network", title, BAD, f"This PC has no real network address ({ip}): Windows made one up because it got none from your router.",
                      tip="Check the cable or the Wi-Fi and that your router is on, then press Find new lights.", action=act("search", "Find new lights"))
    d = app.manager.discovery
    now = p.now()
    net = sum(1 for dev in list(app.manager.devices.values()) if dev.kind in drivers())
    lights = count(net, "network light") + " found"
    if getattr(d, "scanning", 0):
        return Result("network", title, OK, f"This PC is on your network ({ip}) and Glowstage is looking for lights right now.")
    last = getattr(d, "last_scan", 0.0)
    if not last:
        return Result("network", title, WARN, "Glowstage hasn't looked for network lights yet.", action=act("search", "Find new lights"))
    if now - last > 5 * 60:
        return Result("network", title, WARN, f"The last search for network lights was {ago(last, now)}.",
                      action=act("search", "Find new lights"))
    return Result("network", title, OK, f"This PC is on your network ({ip}); {lights}, last looked {ago(last, now)}.",
                  action=act("search", "Find new lights") if not net else None)


def check_remote(app, p: Probes) -> Result | None:
    r = app.remote
    if not r.settings.get("on"):
        return None
    title = "Phone remote"
    d = r.describe()
    if not d["url"]:
        if d["error"] == "This PC isn't on a network":       # (it listens, but there is no address for a phone: switching it off and on changes nothing)
            return Result("remote", title, BAD, d["error"], tip="Connect to your Wi-Fi or a network cable: the phone link shows up in Setup → Phone remote by itself.")
        return Result("remote", title, BAD, d["error"] or "The phone remote is on but isn't listening.",
                      tip="Switch the phone remote off and on again in Setup → Phone remote.")
    parts = urlsplit(d["url"])
    where = f"http://{parts.hostname}:{parts.port}"       # (never the key after ?k=)
    category = p.network_category(parts.hostname or "")
    if category == "Public":
        return Result("remote", title, WARN, f"Listening at {where}, but your network is set to Public.", tip=PUBLIC_TIP)
    if category in ("Private", "DomainAuthenticated"):
        return Result("remote", title, OK, f"Listening at {where}, and your network is private, so phones on it can reach this PC.")
    return Result("remote", title, OK, f"Listening at {where}. Glowstage couldn't read whether your network is Private.",
                  tip="If a phone can't connect, check that the network is set to Private in Windows Settings → Network & internet.")


def check_sound(app, p: Probes) -> Result:
    audio = app.manager.engine.audio
    title = "Sound for the light show"
    exe = getattr(audio, "app_exe", "")
    if exe:
        name = getattr(audio, "app_name", "") or exe
        if audio.app_state == "fallback":
            return Result("sound", title, WARN, f"Glowstage can't listen to just {name} here, so the light show hears everything the PC plays.",
                          tip="Choose what the PC plays under Light show → Listen to, or try the program again.")
        return Result("sound", title, OK, f"The light show listens to {name} only"
                      + (" (it isn't running right now)." if audio.app_state == "not_running" else "."))
    if audio.source:
        if audio.missing:
            return Result("sound", title, BAD, "The microphone you chose isn't there.",
                          tip="Plug it in, or choose another under Light show → Listen to.")
        return Result("sound", title, OK, f"The light show listens to a microphone ({audio.device or 'it opens when the show runs'}).")
    if audio.active and audio.device:
        return Result("sound", title, OK, f"The light show is hearing {audio.device} right now.")
    try:
        heard = p.audio() if p.audio else audio.probe()
    except Exception as e:
        return Result("sound", title, BAD, f"Glowstage can't listen to the PC's sound: {e}.",
                      tip="Check that Windows has a sound output switched on (Settings → System → Sound), then check again.")
    if heard.get("peak", 0) > 0.0005:
        return Result("sound", title, OK, f"Glowstage can hear what {heard['device']} plays.")
    return Result("sound", title, OK, f"Glowstage can listen to {heard['device']}, but nothing was playing just now.",
                  tip="Play some music and check again to see that the sound comes through, and that it isn't muted.")


def check_sound_alerts(app, p: Probes) -> Result | None:
    alerts = getattr(app.manager, "soundalerts", None)
    if alerts is None or not alerts.enabled():
        return None
    title = "Sound alerts"
    on = len(alerts.enabled_kinds())
    where = "Setup → Automatic → Doorbell and other sounds"       # (the row's own name in Setup)
    if alerts.error:
        fix = ("The sound-recognition model is missing from this copy of Glowstage: unzip the download again over it, then restart Glowstage."
               if "model not found" in alerts.error else f"Switch sound alerts off and on again in {where}. If this stays, restart Glowstage.")
        return Result("sound_alerts", title, BAD, f"Sound alerts can't listen: {alerts.error}.", tip=fix)
    if alerts.missing:
        return Result("sound_alerts", title, BAD, "The microphone for sound alerts isn't there, so nothing is heard.",
                      tip=f"Plug it in, or choose another one under {where}.")
    if not on:
        return Result("sound_alerts", title, WARN, "Sound alerts are on, but no kind of sound is switched on.",
                      tip=f"Switch on the sounds you want to see under {where}.")
    return Result("sound_alerts", title, OK, f"Listening for {count(on, 'kind')} of sound with {alerts.device or 'the microphone you chose'}."
                  if alerts.listening else f"Sound alerts are on for {count(on, 'kind')} of sound; the microphone opens in a moment.")


def check_quiet_hours(app, p: Probes) -> Result | None:
    quiet = getattr(app.manager, "quiet", None)
    if quiet is None or not quiet.settings["on"]:
        return None
    title = "Quiet hours"
    start, end = quiet.hours()
    if quiet.active():
        return Result("quiet_hours", title, OK, f"Quiet hours are on until {quiet.until():%H:%M}: pulses for programs and most sound alerts stay dark. "
                      "The smoke or fire alarm and the phone's Find me still show.")
    return Result("quiet_hours", title, OK, f"Quiet hours are on, from {start} to {end}. It isn't that time now.")


def check_weather(app, p: Probes) -> Result | None:
    """Only while a light shows the Weather outside look: it is the one look that needs the internet.
    (It asks nothing itself: it reads what the look has already got.)"""
    m = app.manager
    weather = getattr(getattr(m, "engine", None), "weather", None)
    targets = getattr(m, "stream_targets", None)
    if weather is None or targets is None or not any(getattr(st, "effect", "") == "weather" for _, st in targets()):
        return None
    title = "Weather outside"
    w = weather.describe()
    if w["text"]:
        return Result("weather", title, OK, f"Your lights show the weather in {w['place']}: {w['text']}.")
    return Result("weather", title, WARN, f"Glowstage has no weather for {w['place']} yet, so the look shows no weather.",
                  tip="The look asks Open-Meteo over the internet every 15 minutes: check that this PC is online. It can take a moment after you pick the look.")


def check_screen(app, p: Probes) -> Result:
    title = "Screen sync"
    monitors = p.monitors()
    if not monitors:
        return Result("screen", title, BAD, "Windows doesn't report any display.",
                      tip="Screen sync needs a display that's switched on. Check the cable, then check again.")
    label = screen.names(monitors)
    return Result("screen", title, OK, f"{count(len(monitors), 'display')} found: " + ", ".join(label[m.device] for m in monitors) + ".")


def check_games(app, p: Probes) -> list[Result] | None:
    out: list[Result] = []

    def games() -> None:
        g = app.manager.games
        s, d = g.settings, g.describe()

        def file_game(key: str, title: str, name: str, action: str, what: str, extra: str = "") -> None:
            if not s.get(key):
                return
            info = d[key]
            if not info["found"]:
                out.append(Result(f"game_{key}", title, BAD, f"It's switched on, but Glowstage can't find {name} on this PC.",
                                  tip="Start Steam (or the game's launcher) once, or switch it off in Setup → Games."))
            elif not info["fileThere"]:
                out.append(Result(f"game_{key}", title, BAD, f"{what} is gone.", action=act(action, "Put it back"),
                                  tip=f"{name} reads it when it starts, so restart the game afterwards."))
            else:
                sending = " It's sending right now." if info["receiving"] else ""
                out.append(Result(f"game_{key}", title, OK, f"{what} is in place.{sending}", tip=extra))

        file_game("cs2", "Counter-Strike 2", "Counter-Strike 2", "game_cs2", "The small file in its cfg folder")
        file_game("dota", "Dota 2", "Dota 2", "game_dota", "The small file in its cfg folder",
                  "Dota 2 only sends once you add the launch option -gamestateintegration in Steam.")
        file_game("rl", "Rocket League", "Rocket League", "game_rl", "The Stats API setting in its ini file")
        if s.get("lol"):
            out.append(Result("game_lol", "League of Legends", OK,
                              "In a match right now." if d["lol"]["inMatch"] else "It's on. Your lights follow a match once you're in one."))
        if (d.get("wt") or {}).get("on"):          # (the game's own reading of its setting: a hand-edited file may hold something else than a dict)
            w = d["wt"]
            out.append(Result("game_wt", "War Thunder", OK,
                              ("In a vehicle right now." if w["inVehicle"] else "War Thunder is open. Your lights follow you once you're in a vehicle.") if w["inGame"]
                              else "It's on. Your lights follow the game once you open War Thunder.",
                              tip="" if w["name"] else "Type your in-game name in Setup → Games to get a flash for your kills and when you're lost."))
        if g.racing_on():
            r = d["racing"]
            if r["problem"]:
                out.append(Result("game_racing", "Racing games", BAD, f"{r['problem']}.",
                                  tip="Pick other ports in Setup → Games, or close the program that uses them."))
            else:
                out.append(Result("game_racing", "Racing games", OK,
                                  f"Listening on ports {r['forzaPort']} (Forza), {r['f1Port']} (F1 and DiRT) and {r['outgaugePort']} (BeamNG and Live for Speed); " + (f"{r['seen']} is sending." if r["seen"] else "no racing game is sending yet.")
                                  + (f" Asking the PlayStation at {r['gt7Address']} for Gran Turismo 7." if r.get("gt7Address") else "")))
        e = d.get("elite")
        if e and e["on"] and (e["found"] or e["running"]):      # (a PC without Elite gets no row: there is nothing to check)
            out.append(Result("game_elite", "Elite Dangerous", OK,
                              f"Glowstage reads the files the game writes in Saved Games. The game is running{(' (' + e['where'] + ')') if e['where'] else ''}."
                              if e["running"] else "Glowstage reads the files the game writes in Saved Games. Your lights follow the game once it starts."))

    # (each part on its own: one that fails says so and leaves the others' rows alone)
    for key, title, part in (("games", "Games", games), ("game_obs", "OBS", lambda: out.extend(obs_rows(app))),
                             ("game_mqtt", "Home Assistant (MQTT)", lambda: out.extend(mqtt_rows(app)))):
        try:
            part()
        except Exception as e:
            log.warning("Check %s failed: %s", key, e)
            out.append(Result(key, title, UNKNOWN, "Couldn't check this.", [str(e)] if str(e) else []))
    return out or None


def obs_rows(app) -> list[Result]:
    o = app.manager.obs.describe()
    if not o["on"]:
        return []
    if o["status"] == "connected":
        text = (o["text"] or "Connected to OBS") + "."          # (the words come without a full stop)
        scenes = app.config["settings"].get("obs_scenes")
        looks = {k: v for k, v in scenes.items() if v} if isinstance(scenes, dict) else {}
        if looks:      # (the scene looks, where the on air look is mentioned)
            text += f" Scene looks: {len(looks)} of your {len(o.get('scenes') or [])} scenes have one" + (
                f", and {o['scene']} is on now" + (" with a look" if o["scene"] in looks else " without one") if o.get("scene") else "") + "."
        return [Result("game_obs", "OBS", OK, text)]
    where = "Setup → Automatic → When you stream or record in OBS"
    if o["status"] in ("password", "needs_password"):      # (it answers: what's wrong is the password, not that OBS is closed)
        tip = f"Type OBS's WebSocket password in {where}: it's the one in OBS under Tools → WebSocket Server Settings."
    else:
        tip = f"Start OBS and switch its WebSocket server on (Tools → WebSocket Server Settings), and make sure the port and the password in {where} are the same."
    return [Result("game_obs", "OBS", WARN, (o["text"] or "Glowstage isn't connected to OBS") + ".", tip=tip)]


def mqtt_rows(app) -> list[Result]:
    mq = getattr(app.manager, "mqtt", None)
    q = mq.describe() if mq else None
    if not (q and q["on"]):
        return []
    if q["status"] == "connected":
        return [Result("game_mqtt", "Home Assistant (MQTT)", OK, f"{q['text']}. Your lights are announced to Home Assistant.")]
    return [Result("game_mqtt", "Home Assistant (MQTT)", WARN, (q["text"] or "Glowstage isn't connected to the broker") + ".",
                   tip="Check the broker's address, port, username and password in Setup → Home Assistant (MQTT), and that the Mosquitto add-on is running.")]


def check_updates(app, p: Probes) -> Result:
    title = "Updates"
    cache = app.online.cache
    newer = app.online.update()
    if newer:
        return Result("updates", title, WARN, f"You have {VERSION}, and {newer['version']} is out.",
                      action=act("open_releases", "Open the download page"))
    if not app.config["settings"].get("check_updates", True):
        return Result("updates", title, OK, f"You have {VERSION}. Checking for new versions is switched off in Setup.")
    if not cache.get("checked"):
        return Result("updates", title, WARN, f"You have {VERSION}, but Glowstage hasn't been able to ask GitHub for a newer one yet.",
                      action=act("check_updates", "Check now"), tip="That usually means this PC isn't online.")
    if p.now() - cache["checked"] > STALE_UPDATES:        # (it asks once a day: a week without an answer means this PC hasn't been online)
        return Result("updates", title, WARN, f"You have {VERSION}, but the last time Glowstage could ask GitHub was {day(cache['checked'], p.now())}, so a newer one may be out.",
                      action=act("check_updates", "Check now"), tip="Check that this PC is online.")
    return Result("updates", title, OK, f"You have {VERSION}, the newest one Glowstage knows of (checked {day(cache['checked'], p.now())}).")


def check_backups(app, p: Probes) -> Result:
    title = "Backups"
    folder = backups.folder_for(app.config.path)
    files = [f for f in folder.glob("config-*.json") if backups.NAME.match(f.name)] if folder.is_dir() else []
    if not files:
        return Result("backups", title, WARN, "There's no backup of your settings yet.",
                      tip="Glowstage keeps one the first time you change something on a new day. Setup → Backups can also save a file.")
    newest = max(f.stat().st_mtime for f in files)
    return Result("backups", title, OK, f"{count(len(files), 'backup')}, the newest from {day(newest, p.now())}.")


def check_settings(app, p: Probes) -> Result:
    title = "Settings file"
    path: Path = app.config.path
    if not path.is_file():
        return Result("settings", title, OK, "There's no settings file yet. Glowstage makes it when you change something.")
    try:
        info = path.stat()
        data = json.loads(path.read_text(encoding="utf-8"))
        if not backups.valid(data, loose=True):
            raise ValueError("not Glowstage's settings")
    except (OSError, ValueError) as e:
        return Result("settings", title, BAD, f"The settings file can't be read ({e}).",
                      tip="Restore a copy in Setup → Backups.")
    when = f"{size(info.st_size)}, last saved {day(info.st_mtime, p.now())}"
    if getattr(app.config, "recovered", ""):
        return Result("settings", title, WARN, f"It's readable ({when}), but it was brought back from the copy of {app.config.recovered} because the file could not be read at the start.",
                      tip="Look at Setup → Backups if something is missing.")
    return Result("settings", title, OK, f"It's readable ({when}).")


CHECKS: tuple[tuple[str, str, Callable], ...] = (
    ("lights", "Lights", check_lights),
    ("drops", "Lights that drop off", check_drops),
    ("openrgb", "OpenRGB", check_openrgb),
    ("network", "Network lights", check_network),
    ("remote", "Phone remote", check_remote),
    ("sound", "Sound for the light show", check_sound),
    ("sound_alerts", "Sound alerts", check_sound_alerts),
    ("quiet_hours", "Quiet hours", check_quiet_hours),
    ("weather", "Weather outside", check_weather),
    ("screen", "Screen sync", check_screen),
    ("games", "Games", check_games),
    ("updates", "Updates", check_updates),
    ("backups", "Backups", check_backups),
    ("settings", "Settings file", check_settings),
)


# ---- running them ----------------------------------------------------------------------------

class Run:
    """One run of all the checks. `state()` is what the window polls: every row so far, in order."""

    def __init__(self, app, probes: Probes | None = None, limit: float = LIMIT,
                 checks=CHECKS, clock: Callable[[], float] = time.monotonic):
        self.app, self.probes, self.limit, self.checks, self.clock = app, probes or Probes(), limit, checks, clock
        self._slots: list[list[Result] | None] = [None] * len(checks)     # None: not in yet; []: nothing to show
        self._lock = threading.Lock()
        self._finished = threading.Event()
        self.started = time.time()

    def start(self) -> "Run":
        threading.Thread(target=self._watch, name="setup-check", daemon=True).start()
        return self

    def wait(self, timeout: float | None = None) -> bool:
        return self._finished.wait(timeout)

    def _one(self, i: int) -> None:
        key, title, fn = self.checks[i]
        try:
            got = fn(self.app, self.probes)
        except Exception as e:
            log.warning("Check %s failed: %s", key, e)
            got = Result(key, title, UNKNOWN, "Couldn't check this.", [str(e)] if str(e) else [])
        rows = [] if got is None else [got] if isinstance(got, Result) else list(got)
        with self._lock:
            if self._slots[i] is None:           # (not already given up on)
                self._slots[i] = rows

    def _watch(self) -> None:
        threads = [threading.Thread(target=self._one, args=(i,), name=f"check:{c[0]}", daemon=True)
                   for i, c in enumerate(self.checks)]
        for t in threads:
            t.start()
        deadline = self.clock() + self.limit
        for t in threads:
            t.join(max(0.0, deadline - self.clock()))
        with self._lock:
            for i, slot in enumerate(self._slots):
                if slot is None:
                    key, title, _ = self.checks[i]
                    self._slots[i] = [Result(key, title, UNKNOWN, "This took too long, so Glowstage couldn't check it.")]
        self._finished.set()

    @property
    def done(self) -> bool:
        return self._finished.is_set()

    def results(self) -> list[Result]:
        with self._lock:
            return [r for slot in self._slots if slot for r in slot]

    def state(self) -> dict:
        with self._lock:
            slots = list(self._slots)
        finished = self.done
        rows: list[dict] = []
        for (key, title, _), slot in zip(self.checks, slots):
            if slot is None:
                rows.append({"id": key, "title": title, "level": PENDING, "word": WORDS[PENDING], "text": "Checking…",
                             "details": [], "action": None, "tip": ""})
            else:
                rows += [r.as_dict() for r in slot]
        return {"running": not finished, "rows": rows, "text": as_text(self.results(), app=self.app) if finished else "",
                "counts": {lv: sum(1 for r in rows if r["level"] == lv) for lv in (OK, WARN, BAD, UNKNOWN)}}


NEEDS_FIRST = {BAD: 0, WARN: 1, UNKNOWN: 2}      # (everything else, the fine rows, after these)


def as_text(results: list[Result], now: float | None = None, app=None) -> str:
    """The results as plain text to paste into an issue."""
    stamp = datetime.datetime.fromtimestamp(now or time.time())
    out = [f"Glowstage {VERSION} setup check, {stamp:%Y-%m-%d %H:%M}"]
    for r in sorted(results, key=lambda r: NEEDS_FIRST.get(r.level, len(NEEDS_FIRST))):         # (what needs you first, like the window; the sort is stable)
        out.append(f"[{WORDS[r.level]}] {r.title}: {r.text}")
        out += [f"    - {line}" for line in r.details]
        if r.tip:
            out.append(f"    What to do: {r.tip}")
        elif r.action:
            out.append(f"    What to do: {r.action['label']}")
    return diagnostics.scrub("\n".join(out), app)       # (it is pasted into a public issue: no Windows user name, no key)
