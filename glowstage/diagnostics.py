"""Report a problem (Setup → App): a short summary of this Glowstage for a bug report, which
you see in full before anything leaves the PC, and a GitHub issue with it filled in.

It holds the version, Windows, each light (its name, kind, and whether it answers), how
OpenRGB is doing, which automatic things are on, and the last warnings from the log. Never a
key or a password: not the phone remote's, not CS2's, not a light's token.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from . import backups, hotkeys, servicelink
from .paths import APP_DIR, FROZEN, REPO, SERVICE_DIR, VERSION

LOG = APP_DIR / "glowstage.log"
PROBLEM_LINES = 25
HANG_LINES = 300             # the freezes and crashes part: how much of each file the report takes
CRASH_LINES = 150
SERVICE_LINES = 40
TRACE_LINES = 60
RESTART_TIMES = 10
LINE_CHARS = 240
READ_BYTES = 262144          # (only the end of a file that has grown: the newest is what matters)
FREEZES_HEAD = "Freezes and crashes:"
URL_FREEZE_CHARS = 1500      # (what the issue link keeps of that part)
DUMP_START = re.compile(r"^--- \d{4}-\d\d-\d\d ")
MAX_URL_TEXT = 5000          # GitHub refuses links much longer than ~8000 characters
KEYED = re.compile(r"(?i)\b(k|key|token|password|passwd|pwd|secret|api_?key|access_token)=[^\s&\"')\]<>]+")     # the phone remote's link: ...?k=<key>
API_KEY = re.compile(r"(?i)(/api/(?:v\d+/)?)[A-Za-z0-9_\-]{16,}")      # Hue and Nanoleaf put the key in the address
USER_DIR = re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+)(?!<)[^\\/\"'<>|:*?\r\n]+")      # (a user name can have a space in it)


def windows() -> str:
    try:
        v = sys.getwindowsversion()
        name = "Windows 11" if v.major == 10 and v.build >= 22000 else f"Windows {platform.release()}"
        return f"{name} (build {v.build})"
    except AttributeError:
        return platform.platform()


def recent_problems(path=None, lines: int = PROBLEM_LINES) -> list[str]:
    """The last warnings and errors in the log, one line each, newest last."""
    try:
        text = (path or LOG).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    found = [ln for ln in text if re.match(r"^\d{4}-\d\d-\d\d [\d:,]+ (WARNING|ERROR|CRITICAL) ", ln)]
    return [ln[:240] for ln in found[-lines:]]


def _size(value) -> int:
    """How many in a list that a hand-edited file may have made into something else."""
    return len(value) if isinstance(value, (list, dict)) else 0


def _values(value) -> list:
    return list(value.values()) if isinstance(value, dict) else []


def _home() -> str:
    return str(Path.home())


def _secrets(app) -> set[str]:
    """The keys and passwords this Glowstage holds, so one that turns up in an error or a log line can be wiped."""
    data = getattr(getattr(app, "config", None), "data", None)
    if not isinstance(data, dict):
        return set()
    found = []
    for section, key in backups.SECRETS:
        part = data.get(section)
        found.append(part.get(key) if isinstance(part, dict) else None)
    devices = data.get("devices")
    for dev in devices.values() if isinstance(devices, dict) else ():
        if isinstance(dev, dict):
            found += [dev.get(k) for k in ("token", "key", "username", "password", "app_key", "secret")]
    return {v for v in found if isinstance(v, str) and len(v) >= 6}


def scrub(text: str, app=None) -> str:
    """The text without what must not end up in a public issue: keys and passwords (the ones Glowstage holds, and
    anything written as key=..., a link's ?k=... or a light's /api/<key>), and the Windows user name in a path."""
    for secret in sorted(_secrets(app), key=len, reverse=True):
        text = text.replace(secret, "<hidden>")
    text = KEYED.sub(lambda m: m.group(1) + "=<hidden>", text)
    text = API_KEY.sub(lambda m: m.group(1) + "<hidden>", text)
    home = _home()
    for form in dict.fromkeys((home, home.replace("\\", "\\\\"), home.replace("\\", "/"))):     # (as written, as repr() writes it, with slashes)
        if len(form) > 3:
            text = re.sub(re.escape(form), lambda m: "%USERPROFILE%", text, flags=re.I)
    return USER_DIR.sub(lambda m: m.group(1) + "<user>", text)       # (anyone else's folder, or a name the lines above didn't know)


def service_summary() -> str:
    """Glowstage Service (the setup installs it): "running", "not running" or "not installed"."""
    state = servicelink.describe()
    return "running" if state["running"] else "not running" if state["installed"] else "not installed"


def _tail(path: Path) -> list[str]:
    """The lines at the end of a file (the first may be cut); OSError when it can't be read."""
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - READ_BYTES))
        data = f.read(READ_BYTES)
    return [ln[:LINE_CHARS] for ln in data.decode("utf-8", errors="replace").splitlines()]


def _read(path: Path, what: str, find) -> list[str]:
    """What find() takes out of the file's lines, or one line saying why not (never an exception)."""
    try:
        if not path.exists():
            return [f"{what}: none"]
        return find(_tail(path))
    except Exception as e:      # (locked, a folder, a bad disk: the report goes on)
        return [f"{what}: can't be read ({type(e).__name__})"]


def _capped(head: str, lines: list[str], limit: int) -> list[str]:
    more = len(lines) - limit
    return [head] + lines[:limit] + ([f"... ({more} more lines left out)"] if more > 0 else [])


def _last_hang(lines: list[str]) -> list[str]:
    starts = [i for i, ln in enumerate(lines) if DUMP_START.match(ln)]
    if not starts:
        return ["hang.log: none"]
    return _capped("hang.log, the last time the window froze:", lines[starts[-1]:], HANG_LINES)


def _last_crash(lines: list[str]) -> list[str]:
    blocks, now = [], []
    for ln in lines:
        if ln.startswith("--- started"):
            blocks.append(now)
            now = []
        now.append(ln)
    blocks.append(now)
    real = [[ln for ln in b if ln.strip()] for b in blocks if any(ln.strip() and not ln.startswith("--- started") for ln in b)]
    if not real:
        return ["No crash recorded."]
    return _capped("crash.log, the last native crash:", real[-1], CRASH_LINES)


def _restarts(folder: Path) -> str:
    path = folder / "frozen-restarts.json"
    try:
        if not path.exists():
            return "Started again after a frozen window: never."
        data = json.loads(path.read_text(encoding="utf-8"))
        times = sorted(t for t in data if isinstance(t, (int, float)) and not isinstance(t, bool))
        shown = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) for t in times[-RESTART_TIMES:]]
    except Exception as e:
        return f"Started again after a frozen window: can't be read ({type(e).__name__})."
    return "Started again after a frozen window: " + (", ".join(shown) if shown else "never") + "."


def freezes_and_crashes(folder=None, service_dir=None) -> list[str]:
    """Where the window froze, a native crash, when Glowstage started itself again, what Glowstage Service says."""
    folder = folder or APP_DIR
    out = [FREEZES_HEAD]
    out += _read(folder / "hang.log", "hang.log", _last_hang)
    crash = _read(folder / "crash.log", "crash.log", _last_crash)
    out += ["No crash recorded."] if crash == ["crash.log: none"] else crash
    out.append(_restarts(folder))
    installed = False
    try:
        installed = bool(servicelink.describe()["installed"])
        out.append(f"Service: {service_summary()}")
    except Exception as e:
        out.append(f"Service: can't be read ({type(e).__name__})")
    if installed:
        out += ["service.log, the last lines:"] + _read(
            (service_dir or SERVICE_DIR) / "service.log", "service.log", lambda lines: lines[-SERVICE_LINES:] or ["(empty)"])
    trace = folder / "shutdown-trace.txt"
    try:
        lines = [ln for ln in _tail(trace) if ln.strip()] if trace.exists() else []
    except Exception as e:
        lines = [f"shutdown-trace.txt: can't be read ({type(e).__name__})"]
    if lines:
        out += ["shutdown-trace.txt, the last lines:"] + lines[-TRACE_LINES:]
    return out


def report(app) -> str:
    m = app.manager
    s = app.config["settings"]
    devices = [d.describe() for d in list(m.devices.values()) if d.id not in set(app.config["hidden"])]
    online = sum(1 for d in devices if d["online"])
    out = [f"Glowstage {VERSION} ({'app' if FROZEN else 'from source'}) on {windows()}",
           f"Lights: {len(devices)} ({online} answering)"]
    for d in sorted(devices, key=lambda d: (d["group"], d["kind"], d["name"])):
        state = "answering" if d["online"] else f"not answering: {d['error'] or 'no reason given'}"
        out.append(f"- {d['name']} ({d['kind']}, {d['group']}, {d['pixels']} LEDs): {state}")
    shown = {d["id"] for d in devices}
    balanced = [f"{m.devices[i].name} ({b['warmth']:+d} warmth, {b['max']}% at full)"
                for i in sorted(shown) if i in m.devices and i in (app.config.data.get("balance") or {})
                for b in [m.balance(i)]]
    if balanced:
        out.append("Balanced lights: " + ", ".join(balanced))
    ordered = [f"{m.devices[i].name} ({m.balance(i)['order']})"
               for i in sorted(shown) if i in m.devices and m.balance(i)["order"] != "RGB"]
    if ordered:
        out.append("Lights with a color order: " + ", ".join(ordered))
    left = [m.devices[i].name for i in sorted(m.locked_ids() & shown) if i in m.devices]
    if left:
        out.append("Lights left alone: " + ", ".join(left))
    mine = m.groups_info()
    if mine:
        out.append("Groups: " + ", ".join(f"{g['name']} ({g['lights']} of {len(g['ids'])} lights there)" for g in mine))
    o = m.openrgb.describe()
    out.append(f"OpenRGB: {o.get('status') or '?'}" + (f" ({o['message']})" if o.get("message") else "")
               + (", as administrator" if o.get("elevated") else ""))
    out.append(f"Service: {service_summary()}")
    out.append(f"Razer Synapse: {m.razer.summary()}")
    out.append(f"SteelSeries GG: {m.steelseries.summary()}")
    apps = _size(app.config.data.get("app_looks"))
    out.append("Automatic: " + ", ".join([
        f"games {s.get('auto_game') or 'off'}", f"videos {s.get('auto_video') or 'off'}",
        f"music {'on' if s.get('auto_show') else 'off'}", f"calls {s.get('auto_call') or 'off'}", f"away {s.get('away_lights') or 'off'}", f"idle dim {m.idledim.summary() if hasattr(m, 'idledim') else 'off'}", f"on battery {m.battery.summary() if hasattr(m, 'battery') else 'off'}",
        f"apps {apps}", f"CS2 {'connected' if m.games.settings.get('cs2') else 'off'}",
        f"League of Legends {'on' if m.games.settings.get('lol') else 'off'}",
        f"War Thunder {'on' if m.games.wt_on() else 'off'}",
        f"Dota 2 {'connected' if m.games.settings.get('dota') else 'off'}",
        f"Rocket League {'connected' if m.games.settings.get('rl') else 'off'}",
        f"Elite Dangerous {'on' if m.games.settings.get('elite', True) else 'off'}",
        "Racing games " + (f"on (Forza port {m.games.racing_ports()[0]}, F1 port {m.games.racing_ports()[1]}, OutGauge port {m.games.racing_ports()[2]}, Gran Turismo 7 {'asked' if m.games.racing_gt7() else 'off'}, sees {m.games.racing.seen() or 'no sim'})" if m.games.racing_on() else "off"), f"OBS {m.obs.summary()}",
        f"OBS look {s.get('auto_live') or 'off'}",
        f"OBS scene looks {sum(1 for v in _values(s.get('obs_scenes')) if v)}"]))
    keys = getattr(app, "hotkeys", None)      # (the keys another program already has: which actions)
    taken = [f"{keys.label(a)} {k}" for a, k in keys.taken.items()] if keys else []
    out.append("Also: " + ", ".join([
        f"phone remote {'on' if app.remote.settings.get('on') else 'off'}",
        f"Home Assistant (MQTT) {m.mqtt.summary()}" if hasattr(m, "mqtt") else "Home Assistant (MQTT) off",
        f"hotkeys {hotkeys.summary(s, m.preset_names(), taken)}", f"presets in turn {'on' if m.cycle.active else 'off'}", f"focus timer {'on' if m.focus.active else 'off'}", f"breathing exercise {'on' if m.breathe.active else 'off'}", f"following the wallpaper {'on' if m.wallpaper.active else 'off'}", f"someone's home {'on' if m.presence.active else 'off'}", f"lock keys {m.locks.summary()}, internet display {m.netwatch.summary()}, rain display {m.rainwatch.summary()}", f"mute display {m.micmute.summary()}", f"busy light {m.busy.summary()}", f"volume keys {m.volume.summary()}", f"timer keys {m.timerkeys.summary()}", f"hotkey keys {m.hotkeyglow.summary()}", f"game keys {m.gamekeys.summary()}", f"pulse for programs {m.attention.summary()}", f"sound alerts {m.soundalerts.summary() if hasattr(m, 'soundalerts') else 'off'}", f"clap twice {m.clap.summary() if hasattr(m, 'clap') else 'off'}",f"automatic looks {'paused' if m.automations.paused_until() else 'on'}", f"night limit {m.night.describe()['max']}% now" if m.night.applied is not None else f"night limit {'on' if m.night.settings['on'] else 'off'}", f"quiet hours {m.quiet.summary()}", f"schedules {_size(app.config.data.get('schedules'))}",
        f"sound {m.engine.audio.device or 'not listening now'}"
        + (f" (one program: {m.engine.audio.app_exe}, {m.engine.audio.app_state or 'not yet'})" if getattr(m.engine.audio, "app_exe", "")
           else " (microphone" + (", not there" if m.engine.audio.missing else "") + ")" if m.engine.audio.source else " (PC's sound)")]))
    out += freezes_and_crashes()
    problems = recent_problems()
    out.append("Last warnings in the log:" if problems else "No warnings in the log.")
    out += problems
    return scrub("\n".join(out), app)


def issue_url(text: str) -> str:
    """A new "Something doesn't work" issue with the version, the lights and the summary filled in."""
    if len(text) > MAX_URL_TEXT and FREEZES_HEAD in text:       # (the link keeps the start of the freeze part; the dialog has all of it)
        before, _, rest = text.partition(FREEZES_HEAD)
        part, found, after = rest.partition("Last warnings in the log:")
        if not found:
            part, found, after = rest.partition("No warnings in the log.")
        if len(part) > URL_FREEZE_CHARS:
            text = before + FREEZES_HEAD + part[:URL_FREEZE_CHARS].rsplit("\n", 1)[0] + "\n... (the rest is in the report)\n" + found + after
    if len(text) > MAX_URL_TEXT:
        head, _, tail = text.partition("Last warnings in the log:")
        keep = MAX_URL_TEXT - len(head) - 60
        text = head + "Last warnings in the log (the newest):\n" + tail[-keep:].split("\n", 1)[-1] if keep > 0 else head[:MAX_URL_TEXT]
    names = [ln[2:].split(" (")[0] for ln in text.splitlines() if ln.startswith("- ")]
    lights = ", ".join(names)[:300]
    query = urlencode({"template": "bug_report.yml", "version": VERSION, "lights": lights,
                       "logs": "```\n" + text + "\n```"})
    return f"https://github.com/{REPO}/issues/new?{query}"
