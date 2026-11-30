"""Elite Dangerous lighting. The game keeps two things up to date on purpose, for dashboards and
stream overlays, in your Saved Games folder (Frontier Developments\\Elite Dangerous): Status.json,
rewritten whenever something about your ship changes (a bitfield of flags, the fuel), and the
journal, Journal.*.log, one JSON event per line, appended as you play. Glowstage only reads those
two files, and only while EliteDangerous64.exe runs: nothing is set up, nothing is written, the
game is never touched and nothing reads its memory.

This file holds what is specific to Elite: where the folder is (the Saved Games known folder), how
the game is found running, reading Status.json (parse_status) and the journal (feed_event),
turning both into what the "game_elite" effect (effects.py) needs (EliteState) and the thread that
follows the files (EliteReader). Games (games.py) owns the reader and starts it when the switch in
Setup → Games is on, which is the default.

Status.json "Flags" bits used: 0 docked, 1 landed, 2 landing gear, 3 shields up, 4 supercruise,
5 flight assist off, 6 hardpoints out, 7 in a wing, 8 lights on, 9 cargo scoop, 10 silent running,
11 scooping fuel, 16 FSD mass locked, 17 FSD charging, 18 FSD cooldown, 19 low fuel, 20 overheating,
22 in danger, 23 being interdicted, 24 in the main ship, 25 in a fighter, 26 in an SRV, 28 night
vision, 30 FSD jump. Journal events used: StartJump, FSDJump, SupercruiseEntry, SupercruiseExit,
Docked, Undocked, ShieldState, HullDamage, UnderAttack, Interdicted, Died, Resurrect, Bounty,
FactionKillBond, PVPKill (field names from the public journal manual). Nothing here has run against
the real game: the tests use files written the way the manual describes them."""

from __future__ import annotations

import ctypes
import json
import logging
import math
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from .lol import MIN_GAP, PAUSE, STALE

log = logging.getLogger(__name__)

GAME_EXE = "EliteDangerous64.exe"
STATUS_NAME = "Status.json"
JOURNAL_GLOB = "Journal.*.log"
SAVED_GAMES = "{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}"      # FOLDERID_SavedGames

POLL = 0.25             # seconds between looks at the files while the game runs (Status.json is only read when it changed)
CHECK_EVERY = 2.0       # seconds between looks at whether the game runs (a process list: cheap, but not every frame)
SCAN_EVERY = 5.0        # seconds between looks for a newer journal file (the game starts a new one each session)
IDLE = 1.0              # seconds the reader sleeps while the game isn't running
MAX_STATUS = 100_000    # bytes: a real Status.json is a few hundred, more is not the file we want
MAX_READ = 1 << 20      # the most of a journal one poll reads (a long backlog is taken over a few polls)
MAX_LINE = 1 << 20      # a journal line longer than this without an end is garbage and dropped
JUMP_MAX = 40.0         # seconds a hyperspace jump may last before we stop waiting for FSDJump (a cancelled or lost jump)
DANGER_ATTACK = 6.0     # seconds "in danger" lasts after UnderAttack
DANGER_INTERDICT = 20.0  # ... after being interdicted
SHIELD_GAP = 1.5        # seconds between two "shields down" flashes (shields that flicker up and down are one flash)

# Flags bits
DOCKED, LANDED, GEAR, SHIELDS, SUPERCRUISE, ASSIST_OFF, HARDPOINTS, WING, LIGHTS, SCOOP = (1 << i for i in range(10))
SILENT, SCOOPING = 1 << 10, 1 << 11
MASS_LOCKED, CHARGING, COOLDOWN, LOW_FUEL, HOT = 1 << 16, 1 << 17, 1 << 18, 1 << 19, 1 << 20
DANGER, INTERDICTED, MAIN_SHIP, FIGHTER, SRV, NIGHT_VISION, FSD_JUMP = 1 << 22, 1 << 23, 1 << 24, 1 << 25, 1 << 26, 1 << 28, 1 << 30
IN_SHIP = MAIN_SHIP | FIGHTER

# The moments that flash, strongest first, and how long each lasts (seconds). The next flash starts
# only when the one before is over, plus a pause, so there are never more than three flashes in any
# second (the limit for people sensitive to flashing light, like League, Dota and Rocket League).
FLASHES = ("shields", "hull", "kill", "jump")
LENGTH = {"jump": 0.5, "hull": 0.4, "kill": 1.2, "shields": 0.7}


# ---- finding the files and the game -------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def saved_games() -> Path:
    """The user's Saved Games folder, as Windows says (it can be moved), else the usual place."""
    fallback = Path.home() / "Saved Games"
    if sys.platform != "win32":
        return fallback
    try:
        u = uuid.UUID(SAVED_GAMES)
        guid = _GUID.from_buffer_copy(u.bytes_le)
        shell, ole = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
        shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        shell.SHGetKnownFolderPath.restype = ctypes.c_long
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ptr = ctypes.c_void_p()
        if shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr)) != 0 or not ptr.value:
            return fallback
        try:
            return Path(ctypes.wstring_at(ptr.value))
        finally:
            ole.CoTaskMemFree(ptr)
    except (OSError, AttributeError, ValueError):
        return fallback


def default_folder() -> Path:
    return saved_games() / "Frontier Developments" / "Elite Dangerous"


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32), ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260)]


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]


def find_game(exe: str = GAME_EXE) -> float | None:
    """None when no process called `exe` runs. Otherwise when it started (seconds since 1970), or
    0.0 when Windows won't say (a Status.json is then never taken for a leftover of an older run)."""
    if sys.platform != "win32":
        return None
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Entry)]
    k.Process32FirstW.restype = k.Process32NextW.restype = ctypes.c_int
    k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k.OpenProcess.restype = ctypes.c_void_p
    k.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(_FileTime)] * 4
    k.GetProcessTimes.restype = ctypes.c_int
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = k.CreateToolhelp32Snapshot(0x2, 0)        # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return None
    pid = None
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(_Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == exe.lower():
                pid = entry.th32ProcessID
                break
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    if pid is None:
        return None
    handle = k.OpenProcess(0x1000, 0, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0.0
    try:
        made, gone, kernel, user = (_FileTime() for _ in range(4))
        if not k.GetProcessTimes(handle, ctypes.byref(made), ctypes.byref(gone), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0
        ticks = (made.high << 32) | made.low         # 100 ns since 1601
        return max(0.0, (ticks - 116444736000000000) / 1e7)
    finally:
        k.CloseHandle(handle)


# ---- Status.json --------------------------------------------------------------------------------

def parse_status(text) -> dict | None:
    """Status.json as a dict with an integer "Flags", or None: the game writes the file while we may
    be reading it, so half a file (or anything that isn't a status) is skipped until the next change."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", errors="replace")
    try:
        data = json.loads(text.lstrip("﻿"))
    except (ValueError, AttributeError):
        return None
    if not isinstance(data, dict) or isinstance(data.get("Flags"), bool) or not isinstance(data.get("Flags"), int):
        return None
    return data


def _num(v, default: float = 0.0) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    return n if math.isfinite(n) else default     # (JSON may say NaN or Infinity: not a number to count with)


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


# ---- what happens in the ship -------------------------------------------------------------------

class EliteState:
    """The ship as Status.json and the journal last described it, plus the moments worth a flash with
    when they started. feed_status() takes one Status.json, feed_event() one journal event;
    snapshot() is what the light effect reads."""

    def __init__(self):
        self.lock = threading.Lock()
        self.running = False            # the game runs (set by the reader)
        self.reset()

    def reset(self) -> None:
        """A new session: forget the old one."""
        self.flags = 0
        self.flags2 = 0
        self.fuel = 0.0                 # tons in the main tank
        self.gui = 0
        self.legal = ""
        self.seen = False               # a status came in
        self.shields_up: bool | None = None   # None: not known (docked, on foot, no ship yet)
        self.dead = False
        self.jump = ""                  # "hyperspace" or "supercruise" from StartJump until it ends
        self.jump_at = 0.0
        self.danger_until = 0.0
        self.hull = 1.0
        self.events: dict[str, float] = {}   # charge, jump, arrive, died, resurrect and the flashes -> when
        self.pending: list[tuple[str, float]] = []   # flashes waiting for their turn: (name, since)
        self.busy_until = 0.0
        self._shield_flash = -1e9

    # -- reading --

    def feed_status(self, data: dict, now: float) -> None:
        """One Status.json (already parsed: see parse_status)."""
        with self.lock:
            flags = int(data.get("Flags") or 0) & 0xFFFFFFFF
            flags2 = data.get("Flags2")
            self.flags2 = int(flags2) if isinstance(flags2, int) and not isinstance(flags2, bool) else 0
            fuel = _d(data.get("Fuel"))
            self.fuel = _num(fuel.get("FuelMain"), self.fuel)
            self.gui = int(_num(data.get("GuiFocus")))
            self.legal = str(data.get("LegalState") or "")
            before = self.flags
            self.flags = flags
            if flags & CHARGING and not before & CHARGING:
                self.events["charge"] = now
            if not flags & CHARGING:
                self.events.pop("charge", None)
            if before & FSD_JUMP and not flags & FSD_JUMP and self.jump == "hyperspace" and now - self.jump_at > 1.0:
                self._end_jump(now)          # (the status says the jump is over before FSDJump was written)
            if flags & IN_SHIP and not flags & (DOCKED | LANDED):
                self._shields(bool(flags & SHIELDS), now, False)
            else:
                self.shields_up = None
            self.seen = True
            self._pump(now)

    def feed_event(self, ev: dict, now: float) -> None:
        """One journal event (a dict with an "event" name)."""
        name = ev.get("event")
        with self.lock:
            if name == "StartJump":
                kind = str(ev.get("JumpType") or "").lower()
                if kind in ("hyperspace", "supercruise"):
                    self.jump, self.jump_at = kind, now
                    self.events["jump"] = now
                    if kind == "hyperspace":
                        self._queue("jump", now)
            elif name == "FSDJump":
                self._end_jump(now)
            elif name == "SupercruiseEntry":
                self.flags = (self.flags | SUPERCRUISE) & ~DOCKED
                if self.jump == "supercruise":
                    self.jump = ""
            elif name == "SupercruiseExit":
                self.flags &= ~SUPERCRUISE
            elif name == "Docked":
                self.flags = (self.flags | DOCKED) & ~SUPERCRUISE
                self.jump = ""
            elif name == "Undocked":
                self.flags &= ~(DOCKED | LANDED)
            elif name == "ShieldState":
                self._shields(bool(ev.get("ShieldsUp")), now, True)
            elif name == "HullDamage":
                if ev.get("PlayerPilot", True):
                    self.hull = max(0.0, min(1.0, _num(ev.get("Health"), self.hull)))
                    self._queue("hull", now)
            elif name == "UnderAttack":
                self.danger_until = max(self.danger_until, now + DANGER_ATTACK)
            elif name == "Interdicted":
                self.danger_until = max(self.danger_until, now + DANGER_INTERDICT)
            elif name == "Died":
                self.dead = True
                self.jump = ""
                self.pending.clear()
                self.events["died"] = now
            elif name in ("Resurrect", "LoadGame"):
                if self.dead and name == "Resurrect":
                    self.events["resurrect"] = now
                self.dead = False
                if name == "LoadGame":
                    self.jump = ""
            elif name in ("Bounty", "FactionKillBond", "PVPKill"):
                self._queue("kill", now)
            self._pump(now)

    def feed_line(self, line, now: float) -> bool:
        """One line of the journal. False when it isn't an event (a broken line is just skipped)."""
        try:
            ev = json.loads(line)
        except (ValueError, TypeError):
            return False
        if not isinstance(ev, dict) or not isinstance(ev.get("event"), str):
            return False
        self.feed_event(ev, now)
        return True

    def _end_jump(self, now: float) -> None:
        if self.jump == "hyperspace":
            self.events["arrive"] = now
        self.jump = ""

    def _shields(self, up: bool, now: float, from_journal: bool) -> None:
        was = self.shields_up
        self.shields_up = up
        if not up and (was is True or (from_journal and was is None)) and now - self._shield_flash >= SHIELD_GAP:
            self._shield_flash = now
            self._queue("shields", now)

    def _queue(self, kind: str, now: float) -> None:
        if self.dead or any(p[0] == kind for p in self.pending):     # (nothing flashes while you're dead; the same flash waiting is one flash)
            return
        self.pending.append((kind, now))

    def _pump(self, now: float) -> None:
        """Start the next waiting flash once the one before is over."""
        self.pending = [p for p in self.pending if now - p[1] <= STALE]
        if not self.pending or now < self.busy_until:
            return
        pick = min(self.pending, key=lambda p: FLASHES.index(p[0]))
        self.pending.remove(pick)
        self.events["flash_" + pick[0]] = now
        self.busy_until = now + max(LENGTH[pick[0]] + PAUSE, MIN_GAP)

    # -- asking --

    def where(self) -> str:
        """A few words for the window: where the ship is."""
        f = self.flags
        if self.dead:
            return "destroyed"
        if f & DOCKED:
            return "docked"
        if f & LANDED:
            return "landed"
        if self.jump == "hyperspace" or f & FSD_JUMP:
            return "jumping"
        if f & SUPERCRUISE:
            return "in supercruise"
        if f & SRV:
            return "in the SRV"
        if f & FIGHTER:
            return "in a fighter"
        if self.flags2 & 1 and not f & IN_SHIP:
            return "on foot"
        return "in flight" if f & MAIN_SHIP else ""

    def snapshot(self, now: float) -> dict:
        """What the light effect needs, with ages instead of times."""
        with self.lock:
            if self.jump and now - self.jump_at > JUMP_MAX:
                self.jump = ""
            self._pump(now)
            f = self.flags
            docked = bool(f & (DOCKED | LANDED))
            ship = bool(f & IN_SHIP) and not docked
            return {
                "active": self.running, "seen": self.seen, "where": self.where(),
                "docked": docked, "supercruise": bool(f & SUPERCRUISE) and not docked,
                "hardpoints": bool(f & HARDPOINTS), "silent": bool(f & SILENT), "night": bool(f & NIGHT_VISION),
                "charging": bool(f & CHARGING) and not self.jump, "jump": self.jump,
                "shieldsDown": ship and self.shields_up is False and not self.dead,
                "hot": bool(f & HOT), "lowFuel": bool(f & LOW_FUEL),
                "danger": bool(f & (DANGER | INTERDICTED)) or now < self.danger_until,
                "interdicted": bool(f & INTERDICTED), "dead": self.dead, "hull": self.hull,
                "ago": {k: now - t for k, t in self.events.items()},
            }


# ---- following the files ------------------------------------------------------------------------

class EliteReader:
    """Follows Status.json and the journal while the game runs. Everything it touches is injectable
    for tests: the folder, how the game is found (`find`: None, or when it started) and the clocks.
    step() is one look; the thread calls it every POLL seconds (every IDLE seconds while no game)."""

    def __init__(self, on_change: Callable[[], None] | None = None, folder: Path | str | None = None,
                 find: Callable[[], float | None] | None = None, clock: Callable[[], float] = time.monotonic):
        self.state = EliteState()
        self.on_change = on_change or (lambda: None)
        self._folder = Path(folder) if folder is not None else None
        self.find = find or find_game
        self.clock = clock
        self.running = False
        self._started = 0.0
        self._next_check = 0.0
        self._next_scan = 0.0
        self._status_sig: tuple | None = None
        self._first_scan = True
        self._journal: Path | None = None
        self._offset = 0
        self._buffer = b""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def folder(self) -> Path:
        if self._folder is None:
            self._folder = default_folder()
        return self._folder

    def folder_there(self) -> bool:
        try:
            return self.folder.is_dir()
        except OSError:
            return False

    # -- one look --

    def step(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        if now >= self._next_check:
            self._next_check = now + CHECK_EVERY
            try:
                started = self.find()
            except Exception:
                log.exception("Elite Dangerous: couldn't look for the game")
                started = None
            self._game(started, now)
        if not self.running:
            return
        self._read_status(now)
        if now >= self._next_scan:
            self._next_scan = now + SCAN_EVERY
            self._scan()
        self._read_journal(now)

    def _game(self, started: float | None, now: float) -> None:
        running = started is not None
        if running == self.running:
            return
        self.running = running
        self._status_sig, self._journal, self._offset, self._buffer = None, None, 0, b""
        self._first_scan = True
        self._next_scan = 0.0
        self._started = started or 0.0
        self.state.reset()
        self.state.running = running
        log.info("Elite Dangerous %s", "is running" if running else "has closed")
        self.on_change()

    def _read_status(self, now: float) -> None:
        path = self.folder / STATUS_NAME
        try:
            st = path.stat()
        except OSError:
            return
        sig = (st.st_mtime_ns, st.st_size)
        if sig == self._status_sig:
            return
        if self._started and st.st_mtime < self._started - 2.0:
            self._status_sig = sig          # (left over from an earlier run: the game writes a new one soon)
            return
        if st.st_size > MAX_STATUS:
            self._status_sig = sig
            return
        try:
            text = path.read_bytes()
        except OSError:
            return
        data = parse_status(text)
        if data is None:
            return                          # (half written: looked at again next time, unchanged signature or not)
        self._status_sig = sig
        self.state.feed_status(data, now)

    def _scan(self) -> None:
        """The newest journal. The one that is there when the game is found is followed from its end
        (what happened before isn't news); one that appears later (a new session) from its start."""
        try:
            files = [(p.stat().st_mtime, p) for p in self.folder.glob(JOURNAL_GLOB)]
        except OSError:
            files = []
        first, self._first_scan = self._first_scan, False
        if not files:
            return
        newest = max(files, key=lambda f: (f[0], f[1].name))[1]
        if newest == self._journal:
            return
        self._journal, self._buffer = newest, b""
        try:
            self._offset = newest.stat().st_size if first else 0
        except OSError:
            self._offset = 0

    def _read_journal(self, now: float) -> None:
        path = self._journal
        if path is None:
            return
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size < self._offset:             # shorter than before: not the file we were following
            self._offset, self._buffer = 0, b""
        if size == self._offset:
            return
        try:
            with open(path, "rb") as f:
                f.seek(self._offset)
                data = f.read(MAX_READ)
        except OSError:
            return
        self._offset += len(data)
        self._buffer += data
        end = self._buffer.rfind(b"\n")
        if end < 0:                         # (no whole line yet: the game is mid-write)
            if len(self._buffer) > MAX_LINE:
                self._buffer = b""
            return
        lines, self._buffer = self._buffer[:end], self._buffer[end + 1:]
        for line in lines.split(b"\n"):
            line = line.strip()
            if line:
                self.state.feed_line(line, now)

    # -- the thread --

    def snapshot(self, now: float) -> dict:
        return self.state.snapshot(now)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop = stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop,), name="elite-read", daemon=True)
        self._thread.start()
        log.info("Game lighting: waiting for Elite Dangerous")

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        if self.running:
            self._game(None, self.clock())

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("Elite Dangerous reader failed")
            stop.wait(POLL if self.running else IDLE)
