"""War Thunder lighting. While you play, the game itself serves its state on this PC
(http://127.0.0.1:8111, the same pages its own browser map and tools like WTRTI read): your
throttle in an aircraft, your engine's revs in a tank, your fuel, and the lines of the battle
log (who shot down whom). Nothing is written into the game and nothing reads its memory;
Glowstage only asks, a few times a second, and only while the game (aces.exe) runs.

WtState turns those answers into what the "game_wt" effect (effects.py) needs; WtPoller asks.
Games (games.py) owns the poller and starts it only while the switch in Setup → Games is on."""

from __future__ import annotations

import ctypes
import json
import logging
import re
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from typing import Callable

from .lol import MIN_GAP, PAUSE, STALE

log = logging.getLogger(__name__)

PORT = 8111             # the game's own; a setting, in case someone changed it
EXE = "aces.exe"        # the game's process
FAST, WAIT, IDLE = 0.2, 1.0, 3.0   # seconds between asks: while the game answers (5 a second) / while it runs but doesn't answer yet (loading, a menu) / while it doesn't run at all
MSG_EVERY = 1.0         # the battle log is asked this often (the state, five times a second, tells everything else)
CHECK_EVERY = 3.0       # seconds between looks at whether the game runs
ALIVE = 3.0             # seconds without a good answer after which the game counts as not answering
RUN_GRACE = 8.0         # a running game counts as "in the game" this long after the last look (no answer needed: loading)
LOW_FUEL = 0.15         # an aircraft with less than this share of its fuel left blinks amber
TANK_IDLE, TANK_TOP = 600.0, 1800.0   # a tank's engine revs: where the bar starts, and where it ends at least (the top is learned from the highest revs seen in each tank)
DEAD_MAX = 25.0         # you count as lost this long at most, when the game never says you left the vehicle
TIMEOUT = 0.6           # seconds one ask may take

# The moments that flash, strongest first, and how long each lasts (seconds). The next flash starts
# only when the one before is over, plus a pause, so there are never more than three flashes in any
# second (the limit for people sensitive to flashing light, like League, Dota 2 and Rocket League).
FLASHES = ("death", "my_kill")
LENGTH = {"my_kill": 0.35, "death": 1.3}


# ---- the battle log -----------------------------------------------------------------------------

_KILL = re.compile(r"^(?P<a>.+?\))\s+(?:shot down|destroyed)\s+(?P<b>.+\))\.?\s*$")      # "=TAG= Name (Vehicle) shot down Name (Vehicle)"
_CRASH = re.compile(r"^(?P<a>.+\))\s+has crashed\.?\s*$")                            # "Name (Vehicle) has crashed."


def _token(part: str) -> str:
    """The player's name in "=TAG= Name (Vehicle)": the last word before the vehicle. A squadron
    tag stands in front of it (=TAG=, [TAG], ^TAG^) and names have no spaces in them."""
    head = part.split(" (")[0].strip()
    return head.split()[-1] if head.split() else ""


def _bare(name: str) -> str:
    """The same without the symbols a name may begin with (a cross-play marker, a squad mark)."""
    return re.sub(r"^[^\w]+", "", name.casefold())


def is_me(part: str, mine: str) -> bool:
    """Is this side of a battle log line (name and vehicle) you? `mine` is what you typed."""
    me = _token(mine)
    if not me or " (" not in part:
        return False
    other = _token(part)
    return bool(other) and (other.casefold() == me.casefold() or (bool(_bare(me)) and _bare(other) == _bare(me)))


def classify(msg, mine: str) -> str | None:
    """What a line of the battle log means for you: "kill" (you shot down or destroyed someone),
    "death" (you were shot down, destroyed, or crashed) or None. Without your name: None."""
    if not isinstance(msg, str) or not _token(mine or ""):
        return None
    m = _CRASH.match(msg.strip())
    if m:
        return "death" if is_me(m["a"], mine) else None
    m = _KILL.match(msg.strip())
    if not m:
        return None
    if is_me(m["b"], mine):
        return "death"
    return "kill" if is_me(m["a"], mine) else None


# ---- what the game says -------------------------------------------------------------------------

def _num(v, default: float = 0.0) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    return n if n == n and abs(n) != float("inf") else default


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _throttle(state: dict) -> float:
    """The highest throttle of the engines, in percent: over 100 is WEP, the afterburner."""
    best = 0.0
    for k, v in state.items():
        if isinstance(k, str) and re.fullmatch(r"throttle \d+, %", k):
            best = max(best, _num(v))
    return best


class WtState:
    """The game as it last described itself, plus the moments worth a flash with when they
    started. feed_state() takes the answers of /state and /indicators, feed_messages() one answer
    of /hudmsg; snapshot() is what the light effect reads."""

    def __init__(self):
        self.lock = threading.Lock()
        self.answered = -1e9            # when /state or /indicators last answered (monotonic)
        self.ran = -1e9                 # when the game was last seen running
        self.name = ""                  # your in-game name, as typed in Setup → Games
        self._reset_battle()
        self.in_vehicle = False
        self.kind = ""                  # "air" or "tank"
        self.level = 0.0                # throttle (aircraft) or engine revs (tank), 0..1
        self.wep = False
        self.fuel = 1.0
        self.low_fuel = False
        self.vehicle = ""
        self.peak = 0.0
        self.dead = False
        self.dead_at = -1e9
        self.left = False               # the game said you left the vehicle since you were lost
        self.events: dict[str, float] = {}
        self.pending: list[tuple[str, float]] = []
        self.busy_until = 0.0

    def _reset_battle(self) -> None:
        """A new battle: forget the old log."""
        self.max_id = -1
        self.fresh = True               # first look at this log: what's in it is history, not news

    def set_name(self, name: str) -> None:
        with self.lock:
            self.name = (name or "").strip()

    def set_running(self, running: bool, now: float) -> None:
        with self.lock:
            if running:
                self.ran = now

    # -- reading --

    def feed_state(self, state, indicators, now: float) -> None:
        """The answers of /state and /indicators (None for one that didn't come)."""
        with self.lock:
            state, indicators = (state if isinstance(state, dict) else None), (indicators if isinstance(indicators, dict) else None)
            if state is None and indicators is None:
                return                  # nothing answered: the grace period decides when it counts as gone
            self.answered = now
            if state is not None and state.get("valid") is True:
                self.in_vehicle, self.kind = True, "air"
                thr = _throttle(state)
                self.level, self.wep = max(0.0, min(1.0, thr / 100)), thr > 100.5
                full, now_fuel = _num(state.get("Mfuel0, kg")), _num(state.get("Mfuel, kg"))
                self.fuel = max(0.0, min(1.0, now_fuel / full)) if full > 0 else 1.0
                self.low_fuel = full > 0 and self.fuel < LOW_FUEL
            elif indicators is not None and indicators.get("valid") is True:
                self.in_vehicle = True
                self.kind = "air" if indicators.get("army") == "air" else "tank"
                self.wep = self.low_fuel = False
                self.fuel = 1.0
                if self.kind == "tank":
                    vehicle = str(indicators.get("type") or "")
                    if vehicle != self.vehicle:
                        self.vehicle, self.peak = vehicle, 0.0     # (another tank: its own top)
                    rpm = _num(indicators.get("rpm"))
                    self.peak = max(self.peak, rpm)
                    self.level = max(0.0, min(1.0, (rpm - TANK_IDLE) / (max(self.peak, TANK_TOP) - TANK_IDLE)))
                else:
                    self.level = 0.0
            else:
                self.in_vehicle, self.kind, self.level, self.wep, self.low_fuel = False, "", 0.0, False, False
            if self.dead:
                if not self.in_vehicle:
                    self.left = True
                elif self.left or now - self.dead_at > DEAD_MAX:
                    self.dead = False       # the next vehicle: the base comes back
            self._pump(now)

    def feed_messages(self, data, now: float) -> None:
        """One answer of /hudmsg: {"events": [...], "damage": [{"id", "msg", "time"}, ...]}."""
        with self.lock:
            if not isinstance(data, dict):
                self._pump(now)
                return
            lines = [e for e in (data.get("damage") if isinstance(data.get("damage"), list) else []) if isinstance(e, dict)]
            ids = [e["id"] for e in lines if isinstance(e.get("id"), int)]
            top = max(ids, default=-1)
            if self.max_id >= 0 and (top < self.max_id or not ids):
                self._reset_battle()        # the numbers went back (or the log is empty again): a new battle
            news = [e for e in lines if isinstance(e.get("id"), int) and e["id"] > self.max_id]
            self.max_id = max(self.max_id, top)
            if self.fresh:
                self.fresh = False
                self._pump(now)
                return
            batch = {classify(e.get("msg"), self.name) for e in news} - {None}
            if "death" in batch:
                self.dead, self.dead_at, self.left = True, now, not self.in_vehicle
                self._queue("death", now)
            elif "kill" in batch:
                self._queue("my_kill", now)
            self._pump(now)

    def _queue(self, kind: str, now: float) -> None:
        self.pending.append((kind, now))

    def _pump(self, now: float) -> None:
        """Start the next waiting flash once the one before is over."""
        self.pending = [p for p in self.pending if now - p[1] <= STALE]
        if not self.pending or now < self.busy_until:
            return
        pick = min(self.pending, key=lambda p: FLASHES.index(p[0]))
        self.pending.remove(pick)
        self.events[pick[0]] = now
        self.busy_until = now + max(LENGTH[pick[0]] + PAUSE, MIN_GAP)

    # -- asking --

    def receiving(self, now: float) -> bool:
        """The game answers."""
        return now - self.answered < ALIVE

    def in_game(self, now: float) -> bool:
        """War Thunder is open: it answers, or its process runs (it doesn't answer while it loads)."""
        return self.receiving(now) or now - self.ran < RUN_GRACE

    def snapshot(self, now: float) -> dict:
        """What the light effect needs, with ages instead of times."""
        with self.lock:
            self._pump(now)
            seen = self.receiving(now)
            vehicle = seen and self.in_vehicle
            return {
                "inGame": self.in_game(now), "receiving": seen, "inVehicle": vehicle, "kind": self.kind if vehicle else "",
                "level": self.level if vehicle else 0.0, "wep": self.wep and vehicle,
                "fuel": self.fuel, "lowFuel": self.low_fuel and vehicle,
                "dead": self.dead, "named": bool(_token(self.name)),
                "ago": {k: now - t for k, t in self.events.items()},
            }


# ---- is the game running ------------------------------------------------------------------------

def process_running(exe: str = EXE) -> bool:
    """Is a process with this file name running? Windows' own list of processes (nothing is opened or read)."""
    if sys.platform != "win32":
        raise OSError("not Windows")

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes, k32.CreateToolhelp32Snapshot.restype = [wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.Process32FirstW.restype = k32.Process32NextW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)            # TH32CS_SNAPPROCESS
    if snap in (None, wintypes.HANDLE(-1).value):
        raise OSError("no list of processes")
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        want = exe.casefold()
        while ok:
            if entry.szExeFile.casefold() == want:
                return True
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
        return False
    finally:
        k32.CloseHandle(snap)


_opener = None


def fetch_live(port: int, path: str, timeout: float = TIMEOUT):
    """One page of the game's own server, as JSON. Raises (refused, timeout, half an answer) while it doesn't answer."""
    global _opener
    if _opener is None:
        _opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with _opener.open(f"http://127.0.0.1:{int(port)}{path}", timeout=timeout) as r:
        return json.loads(r.read(4_000_000))


# ---- asking the game ----------------------------------------------------------------------------

class WtPoller:
    """Asks the game five times a second for its state (the battle log once a second) while it
    runs and answers. `fetch(path)` and `running()` are injectable so tests never open a socket."""

    def __init__(self, on_change: Callable[[], None] | None = None, fetch: Callable[[str], object] | None = None,
                 running: Callable[[], bool] | None = None, clock: Callable[[], float] = time.monotonic):
        self.state = WtState()
        self.on_change = on_change or (lambda: None)
        self.port = PORT
        self.fetch = fetch or (lambda path: fetch_live(self.port, path))
        self.running = running or process_running
        self.clock = clock
        self.runs = False               # the game's process runs (as last looked)
        self.answering = False          # the last ask got an answer
        self._checked = -1e9
        self._msgs = -1e9
        self._was = False
        self._said = False              # the silence is logged once, not for every ask
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _get(self, path: str):
        try:
            data = self.fetch(path)
        except Exception as e:          # refused, a timeout, half an answer: the game isn't answering right now
            if not self._said:
                self._said = True
                log.info("War Thunder isn't answering on port %s: %s", self.port, e)
            return None
        self._said = False
        return data

    def poll_once(self, now: float | None = None) -> bool:
        """One round of asks. True if the game answered."""
        now = self.clock() if now is None else now
        if now - self._checked >= CHECK_EVERY:
            self._checked = now
            try:
                self.runs = bool(self.running())
            except Exception as e:      # no list of processes: just ask, a closed port answers at once
                log.debug("Can't tell whether War Thunder runs: %s", e)
                self.runs = True
        self.state.set_running(self.runs, now)
        self.answering = False
        if self.runs:
            state = self._get("/state")
            indicators = None
            if not (isinstance(state, dict) and state.get("valid") is True):
                indicators = self._get("/indicators")      # (a tank, or the hangar: the aircraft's own state says nothing)
            self.state.feed_state(state, indicators, now)
            self.answering = isinstance(state, dict) or isinstance(indicators, dict)
            if self.answering and now - self._msgs >= MSG_EVERY:
                self._msgs = now
                self.state.feed_messages(self._get("/hudmsg?lastEvt=-1&lastDmg=-1"), now)
        else:
            self._said = False
        if self.state.in_game(now) != self._was:
            self._was = not self._was
            self.on_change()
        return self.answering

    def snapshot(self, now: float) -> dict:
        return self.state.snapshot(now)

    def in_game(self, now: float) -> bool:
        return self.state.in_game(now)

    def receiving(self, now: float) -> bool:
        return self.state.receiving(now)

    def set_name(self, name: str) -> None:
        self.state.set_name(name)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop = stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop,), name="wt-poll", daemon=True)
        self._thread.start()
        log.info("Game lighting: listening for War Thunder")

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        self.answering = False

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.poll_once()
            except Exception:
                log.exception("War Thunder poll failed")
            stop.wait(FAST if self.answering else WAIT if self.runs else IDLE)
