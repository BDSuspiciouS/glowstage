"""Control the lights from a shortcut, a Stream Deck or a script:

    Glowstage.exe --preset "Movie night"
    Glowstage.exe --group room --color "#ffb46b" --brightness 40
    Glowstage.exe --toggle

The options are read here (parse), handed to the copy that is already running (CommandBox: a small
file in the app's data folder and a named event, no TCP port: Windows reserves random port ranges
on this kind of PC) and run on the lights with the same calls as the tray menu (run).

Every command is a file of its own in the commands folder, so two that arrive close together can't
overwrite each other: the running copy takes all that are there, oldest first, each time the event
fires. A file is written under a temporary name and renamed, so it is never read half written.
"""

from __future__ import annotations

import functools
import itertools
import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, fields
from pathlib import Path

from . import winutil
from .paths import COMMAND_DIR, launch_command

log = logging.getLogger(__name__)

EVENT = "Glowstage.Command"
POWER = {"--on": "on", "--off": "off", "--toggle": "toggle"}
VALUED = ("--preset", "--brightness", "--color", "--effect", "--group", "--flash", "--times")
MAX_NAME = 80
_COUNT = itertools.count()    # (every command of this process gets its own name, whichever box sent it)
STALE = 120          # seconds: a command file older than this was left by a copy that never ran it
RETRY_MS = 500       # milliseconds until a file that couldn't be taken off the folder is tried again
IDLE_MS = 5000       # milliseconds the loop sleeps with nothing waiting (a command wakes it at once, by the event)
READY_WAIT = 20      # seconds a command waits for the lights to connect after a cold start

# What Setup → App lists: (options, what it does). The window puts the program's path in front.
HELP = (
    ("--on", "Switch the lights on"),
    ("--off", "Switch the lights off"),
    ("--toggle", "Off when any light is on, on when none is"),
    ('--preset "Movie night"', "Apply a preset"),
    ("--brightness 40", "Brightness from 0 to 100, for the lights that are on"),
    ('--color "#ffb46b"', "A plain color on the lights"),
    ('--effect "Aurora"', "A look, by its name"),
    ("--group room --off", "Only the lights of pc, room or one of your groups"),
    ('--flash "#00e05a" --times 3', "A soft pulse in a color, then your lights go on as they were: a doorbell, a finished download (1 to 5 times)"),
)


def command_text(*args: str) -> str:
    """The line that starts this app with `args`, to paste into a shortcut, a Stream Deck button or a script."""
    return subprocess.list2cmdline(launch_command(*args))


@functools.cache
def _help() -> tuple[str, tuple]:
    return command_text(), tuple((args, text) for args, text in HELP)


def help_for_window() -> dict:
    """What Setup → App shows: the start of every command line, and each option with its explanation.
    Worked out once: the window asks for it with every full state, and it never changes while we run."""
    prefix, rows = _help()
    return {"prefix": prefix, "rows": [{"args": args, "text": text} for args, text in rows]}


@dataclass(frozen=True)
class Command:
    """What to do, already checked for shape. (Whether a preset, look or group exists is for run.)"""
    preset: str | None = None
    power: str | None = None          # on | off | toggle
    brightness: int | None = None
    color: str | None = None          # #rrggbb
    effect: str | None = None
    group: str | None = None
    flash: str | None = None          # #rrggbb: a pulse in this color, then back (attention.notify)
    times: int | None = None          # ... this many times (1 to 5)

    def is_empty(self) -> bool:
        return all(getattr(self, f.name) is None for f in fields(self))

    def to_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None}

    def words(self) -> str:
        """The command as it would be typed, for the history Undo keeps: "Command: --off --group room"."""
        parts = []
        if self.preset:
            parts.append(f'--preset "{self.preset}"' if " " in self.preset else f"--preset {self.preset}")
        if self.power:
            parts.append("--" + self.power)
        if self.brightness is not None:
            parts.append(f"--brightness {self.brightness}")
        if self.color:
            parts.append(f"--color {self.color}")
        if self.effect:
            parts.append(f'--effect "{self.effect}"' if " " in self.effect else f"--effect {self.effect}")
        if self.group:
            parts.append(f'--group "{self.group}"' if " " in self.group else f"--group {self.group}")
        return "Command: " + " ".join(parts)

    @classmethod
    def from_dict(cls, data) -> "Command":
        """From a file: checked again, since a file can be edited by hand. Bad parts are dropped."""
        data = data if isinstance(data, dict) else {}
        power = data.get("power")
        return cls(preset=_name(data.get("preset")), power=power if power in ("on", "off", "toggle") else None,
                   brightness=_brightness(data.get("brightness")), color=_color(data.get("color")),
                   effect=_name(data.get("effect")), group=_name(data.get("group")),
                   flash=_color(data.get("flash")), times=_times(data.get("times")))


@dataclass
class Parsed:
    command: Command
    asked: bool                       # an option of this feature was there: don't open the window
    problems: list[str]               # what was ignored, for the log


def _name(value) -> str | None:
    """A preset, look or group name: control characters (a newline, a tab, an escape) become spaces, so a
    name can't forge a line in the log or the Undo history; cut at MAX_NAME."""
    value = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", value).strip() if isinstance(value, str) else ""
    return value[:MAX_NAME] if value else None


def _brightness(value) -> int | None:
    if isinstance(value, str):
        value = value.strip().rstrip("%").strip()
        if not re.fullmatch(r"\d{1,3}", value):
            return None
    elif isinstance(value, bool) or not isinstance(value, int):
        return None
    n = int(value)
    return n if 0 <= n <= 100 else None


def _times(value) -> int | None:
    """How many pulses of --flash: 1 to 5."""
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"\d", value):
            return None
    elif isinstance(value, bool) or not isinstance(value, int):
        return None
    n = int(value)
    return n if 1 <= n <= 5 else None


def _color(value) -> str | None:
    """#rrggbb, rrggbb or #rgb, as #rrggbb. (The # is optional: it starts a comment in some scripts.)"""
    text = value.strip().lstrip("#").lower() if isinstance(value, str) else ""
    if re.fullmatch(r"[0-9a-f]{3}", text):
        text = "".join(c * 2 for c in text)
    return f"#{text}" if re.fullmatch(r"[0-9a-f]{6}", text) else None


def parse(argv: list[str]) -> Parsed:
    """The light commands in an argument list (without the program). Other options (--minimized,
    --after 123, ...) are not ours and are skipped. A bad value is left out and named in `problems`."""
    seen: dict[str, str] = {}
    problems: list[str] = []
    asked = False
    power = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        key, eq, value = arg.partition("=")
        if arg in POWER:
            asked = True
            if power and power != POWER[arg]:
                problems.append(f"{arg} replaces --{power}: only one of --on, --off and --toggle counts")
            power = POWER[arg]
        elif key in VALUED:
            asked = True
            if not eq:
                if i < len(argv) and not argv[i].startswith("--"):
                    value = argv[i]
                    i += 1
                else:
                    problems.append(f"{key} needs a value")
                    continue
            seen[key] = value
    clean = {"--preset": _name, "--brightness": _brightness, "--color": _color, "--effect": _name, "--group": _name,
             "--flash": _color, "--times": _times}
    got: dict[str, object] = {}
    for key, value in seen.items():
        result = clean[key](value)
        if result is None:
            problems.append(f"{key} {value!r} isn't a valid value: ignored")
        else:
            got[key[2:]] = result
    if "times" in got and "flash" not in got:
        problems.append("--times goes with --flash: ignored")
        del got["times"]
    if "color" in got and "effect" in got:
        problems.append("--color and --effect together: the effect counts")
        del got["color"]
    return Parsed(Command(power=power, **got), asked, problems)


# ---- handing a command to the running copy ---------------------------------------------------

class CommandBox:
    """The folder of waiting commands and the event that says there is one. `event` and `folder`
    are arguments so a test never touches the real ones."""

    def __init__(self, folder: Path = COMMAND_DIR, event: str = EVENT, max_age: float = STALE):
        self.folder = Path(folder)
        self.event_name = event
        self.max_age = max_age
        self._event = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _handle(self):
        if self._event is None:
            self._event = winutil.open_event(self.event_name)
        return self._event

    def send(self, command: Command) -> Path:
        """Put a command down and wake the running copy."""
        self.folder.mkdir(parents=True, exist_ok=True)
        name = f"{time.time_ns():020d}-{os.getpid():08d}-{next(_COUNT):04d}"
        tmp, final = self.folder / f"{name}.tmp", self.folder / f"{name}.json"
        tmp.write_text(json.dumps(command.to_dict()), encoding="utf-8")
        for attempt in range(40):       # (a virus scanner or the reader can hold a file for a moment)
            try:
                os.replace(tmp, final)      # (the file shows up whole or not at all)
                break
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.025)
        winutil.set_event(self._handle())
        return final

    def take(self) -> list[Command]:
        """Every command that is waiting, oldest first, taken off the folder. Files that are old or
        damaged are dropped (and logged)."""
        try:
            files = sorted(self.folder.glob("*.json"))
        except OSError:
            return []
        out = []
        for path in files:
            data = None
            try:
                old = time.time() - path.stat().st_mtime > self.max_age
            except OSError:
                continue                    # (gone meanwhile)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except OSError:
                if not old:
                    continue                # (held for a moment, by a virus scanner say: the next round reads it)
                log.warning("Dropped a command file that couldn't be read: %s", path.name)
            except ValueError:
                log.warning("Dropped a command file that couldn't be read: %s", path.name)
                old = True
            try:
                path.unlink()
            except OSError:
                continue            # (still in use: the next round takes it)
            if old:
                if data is not None:
                    log.info("Dropped an old command: %s", data)
                continue
            command = Command.from_dict(data)
            if not command.is_empty():
                out.append(command)
        return out

    def serve(self, handler) -> None:
        """Run `handler(command)` for every command that comes in, one after the other, on a thread."""
        handle = self._handle()

        def loop() -> None:
            signalled = True            # (what was already there when we started)
            left = False
            while not self._stop.is_set():
                if signalled:
                    for command in self.take():
                        try:
                            handler(command)
                        except Exception:
                            log.exception("Could not run the command %s", command)
                    left = any(self.folder.glob("*.json"))
                # The event says a command came in (at once). A file that couldn't be taken off the folder is
                # tried again soon; with nothing left the folder is only looked at now and then, in case
                # a sender ended between putting the file down and setting the event.
                signalled = winutil.wait_event(handle, RETRY_MS if left else IDLE_MS) or any(self.folder.glob("*.json"))

        self._thread = threading.Thread(target=loop, name="commands", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            winutil.set_event(self._handle())      # (wakes the loop out of its wait)
            self._thread.join(2)


# ---- running a command on the lights ---------------------------------------------------------

def wait_until_ready(m, timeout: float = READY_WAIT, poll: float = 0.25, sleep=time.sleep, clock=time.monotonic) -> bool:
    """After a cold start: wait until the saved lights have had their chance to connect (they take
    the look that was set meanwhile when they do). False if that took the whole `timeout`."""
    end = clock() + timeout
    while clock() < end:
        if m.devices and not m.connecting():
            return True
        sleep(poll)
    return False


def _key(text: str) -> str:
    return re.sub(r"[\s_-]+", " ", text).strip().casefold()


def _effect_id(text: str) -> str | None:
    """The look called `text`: its id ("music_show") or its name ("Light show"), in any case."""
    from . import effects, follow
    want = _key(text)
    # ("Same as another light" needs a light to follow, which a command can't name: it is chosen in the window)
    return next((fx.id for fx in effects.EFFECTS.values() if fx.id != follow.EFFECT and want in (_key(fx.id), _key(fx.name))), None)


def _preset_name(m, text: str) -> str | None:
    names = m.preset_names()
    return next((n for n in names if n == text), None) or next((n for n in names if n.casefold() == text.casefold()), None)


def _scope(m, group: str | None):
    """The lights a command reaches (None: all) and how to tell if any of them is on. Raises
    ValueError for a group that isn't there."""
    if group is None:
        return None, m.any_on
    if group.casefold() in ("pc", "room"):
        which = group.casefold()
        with m.lock:
            ids = [i for i in m.targets() if (m.devices[i].group == "pc") == (which == "pc")]
        return ids, lambda: m.group_any_on(which)
    found = m.find_group(group)
    if found is None:
        raise ValueError(f"There's no group called {group}")
    return m.group_lights(found), lambda: m.custom_any_on(found)


def run(m, command: Command) -> bool:
    """Do what the command says, with the same calls as the tray menu: Undo covers it and lights
    you leave alone stay as they are. Anything that isn't there (a preset, a look, a group) is
    logged and left out. --flash comes last, on top of what the rest made. True when something
    changed (a flash changes nothing: the lights go on as they were)."""
    with m.cause("Command line"):
        changed = _change(m, command)
    if command.flash:
        _flash(m, command)
    return changed


def _flash(m, command: Command) -> None:
    from .attention import telling      # (here, so a command that only changes lights doesn't load it)
    quiet = getattr(m, "quiet", None)
    if quiet is not None and quiet.holds("script"):
        log.info("Command: flash held back by quiet hours")
        return
    try:
        ids, _ = _scope(m, command.group)
        if ids is not None and not ids:
            log.info("Command: no lights in %s to flash right now", command.group)
            return
        with telling("A pulse from the command line", "Command line"):
            count = m.attention.notify(command.flash, ids, command.times or 1)
        log.info("Command: flash %s on %d light%s", command.flash, count, "" if count == 1 else "s")
    except ValueError as e:
        log.warning("Command: --flash: %s", e)


def _change(m, command: Command) -> bool:
    changed = False

    def change() -> None:       # (one Undo step for the whole command: remembered before the first change)
        nonlocal changed
        if not changed:
            m.remember(command.words())
            changed = True

    if command.preset:
        name = _preset_name(m, command.preset)
        if name is None:
            log.warning("Command: there's no preset called %s", command.preset)
        else:
            change()
            m.apply_preset(name)
            if command.group:
                log.info("Command: a preset sets the lights it names, --group %s doesn't narrow it", command.group)
    look: dict | None = None
    if command.effect:
        fx = _effect_id(command.effect)
        if fx is None:
            log.warning("Command: there's no look called %s", command.effect)
        else:
            look = {"mode": "effect", "effect": fx}
    elif command.color:
        look = {"mode": "color", "color": command.color}
    if look is None and command.power is None and command.brightness is None:
        return changed
    try:
        ids, any_on = _scope(m, command.group)
    except ValueError as e:
        log.warning("Command: %s", e)
        return changed
    if ids is not None and not ids:
        log.info("Command: no lights in %s right now", command.group)
        return changed
    power = {"on": True, "off": False}.get(command.power)
    if command.power == "toggle":
        power = not any_on()
    if look is not None:
        change()
        m.update(ids, {**look, **({} if power is not None else {"on": True})})
    if command.brightness is not None:
        # With a look or a switch in the same command it reaches the lights they name; alone, the lights that are on.
        with m.lock:
            pool = m.targets(ids)
            if look is None and power is None:
                pool = [i for i in pool if i in m.states and m.states[i].on]
        if pool:
            change()
            m.update(pool, {"brightness": command.brightness})
    if power is not None:
        change()
        m.update(ids, {"on": power})
    return changed
