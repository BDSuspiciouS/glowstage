"""One light that turns a dim warning color while the PC has no internet (Setup → Automatic: "Show when the internet is down").

For a gamer or a streamer: when the game lags or the stream drops, one look at the light tells you
whether it is the connection. Off until you switch it on and pick a light.

  - Windows already knows: it checks the connection by itself (the network icon in the taskbar), and
    Glowstage only asks it, every 5 seconds, while the switch is on and a light is chosen. Glowstage
    sends nothing over the network for this.
  - Only after 20 seconds without internet does the light change, so a blip or a router that restarts
    doesn't flicker it. It goes back to its own look the moment the internet is back.
  - The color is a steady, dim orange-red (never above 30% of the light, and never above the light's
    own brightness). With "Color-blind friendly signals" on it is the orange of signals.py.
  - If Windows can't say (the call fails, or this isn't Windows), the setting shows "can't tell on
    this PC" and nothing happens: no color, nothing in the log but one line.
  - "Why did my lights change?" gets two entries, marked as signals with no Undo step: "Internet is down:
    showing it on <light>" when the light takes the warning and "Internet is back" when the internet returns
    (not one for every look, and none when no light could show it).

The rules of a light that is held, the way micmute.py holds the light that shows a muted microphone:
the light's worker is handed a plain color and, afterwards, the light's real state again (nothing is
saved: the look simply continues). While the light is ours, manager.stream_targets skips it, so a look
that is drawn every frame doesn't draw over it, and the night limit applies to it like to anything
else (manager.py asks effective()). Where this goes further than micmute.py:
  - a light that is off stays off, and one that is off line waits (micmute switches an off light on,
    because a muted microphone is urgent; a dark room with the internet down isn't);
  - a light you leave alone is not used, even when you picked it (the same rule as micmute.py);
  - the light that shows a muted microphone keeps the mute's color: the mute wins, this waits; so does the light that
    shows "I'm busy" (busy.py, right behind the mute and in front of this one);
  - "Show when rain is on the way" (rainwatch.py) waits behind this one on a shared light, and comes back
    when this lets go;
  - the light show doesn't take the light away (as with the mute): while the show runs, the show plays
    on the other lights and this one keeps the warning;
  - a change made to the light meanwhile (by hand, a preset, the PC being locked or away) is its real
    state and shows at once: the warning lets go and doesn't come back until the next time the
    internet goes down. (Only the start of the light show is taken back over.)

It can't get stuck: switching the setting off, choosing another light, the app stopping and Windows
no longer being able to tell all give the light back at once (switching and choosing don't wait for
the next look), and so does the internet coming back.

Windows is spoken to through ctypes (no extra packages), with the helpers micmute.py has: the Network
List Manager (CLSID_NetworkListManager) answers GetConnectivity with flags; the internet is
NLM_CONNECTIVITY_IPV4_INTERNET or NLM_CONNECTIVITY_IPV6_INTERNET. It only reads. Everything that
touches Windows sits in `read_connectivity`; tests give `NetWatch` a stand-in for it.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time

from . import signals
from .colors import RGB, rgb_to_hex

log = logging.getLogger(__name__)

POLL = 5.0              # seconds between two looks at the connection
DOWN_AFTER = 20.0       # seconds without internet before the light changes
DIM = 30                # the warning's brightness (percent), or the light's own when that is lower ...
DIM_LEAST = 10          # ... but a very dim light still gets at least this much

# NLM_CONNECTIVITY (netlistmgr.h)
NLM_IPV4_INTERNET = 0x40
NLM_IPV6_INTERNET = 0x400
NLM_KNOWN = 0x7FF       # every flag the enum has: more than that means we asked the wrong method

CLSID_NETWORK_LIST_MANAGER = "{DCB00C01-570F-4A9B-8D69-199FDBA5723B}"
IID_NETWORK_LIST_MANAGER = "{DCB00000-570F-4A9B-8D69-199FDBA5723B}"
# vtable: IUnknown 0-2, IDispatch 3-6, then INetworkListManager: GetNetworks 7, GetNetwork 8,
# GetNetworkConnections 9, GetNetworkConnection 10, get_IsConnectedToInternet 11, get_IsConnected 12,
# GetConnectivity 13
GET_CONNECTIVITY = 13


def clean_light(value) -> str:
    """"" (no light) or a light's id."""
    return str(value or "").strip()[:200]


def has_internet(flags: int) -> bool:
    return bool(flags & (NLM_IPV4_INTERNET | NLM_IPV6_INTERNET))


def read_connectivity() -> int:
    """Windows' NLM_CONNECTIVITY flags right now. Read only. Raises OSError when Windows won't say."""
    from .micmute import CLSCTX_ALL, _check, _com, _guid, _interface, _method      # (the Windows helpers live there)
    try:
        with _com():
            ole = ctypes.WinDLL("ole32")
            manager = ctypes.c_void_p()
            _check(ole.CoCreateInstance(ctypes.byref(_guid(CLSID_NETWORK_LIST_MANAGER)), None, CLSCTX_ALL,
                                        ctypes.byref(_guid(IID_NETWORK_LIST_MANAGER)), ctypes.byref(manager)))
            with _interface(manager.value):
                flags = ctypes.c_int(0)
                _method(manager.value, GET_CONNECTIVITY, ctypes.POINTER(ctypes.c_int))(ctypes.byref(flags))
                if flags.value < 0 or flags.value & ~NLM_KNOWN:
                    raise OSError(f"the network list answered something unexpected (0x{flags.value & 0xFFFFFFFF:X})")
                return flags.value
    except OSError:
        raise
    except Exception as e:                  # (not Windows, no ctypes.WinDLL ...)
        raise OSError(str(e)) from e


def how_long(seconds: float) -> str:
    """"less than a minute", "1 minute", "5 minutes", "2 hours"."""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 120:
        return f"{minutes} minute" + ("" if minutes == 1 else "s")
    return f"{minutes // 60} hours"


class NetWatch:
    def __init__(self, manager, connectivity=None, clock=None, threaded: bool = True):
        self.m = manager
        self._read = connectivity or read_connectivity
        self._clock = clock or time.monotonic
        self._threaded = threaded
        self._state = "off"                # off | checking | up | down | unknown
        self.painted: str | None = None    # the light that shows it now (its id)
        self._seen = None                  # the state that light had when we took it
        self._since: float | None = None   # when the internet was first seen down (this time)
        self._yielded = False              # the light was changed meanwhile: not taken back until the internet is
        self._yielded_on = ""              # ... that light (choosing another one gives the warning a light you haven't touched)
        self._said = False                 # "Internet is down" is in the log
        self._told: list[str] = []         # the light "Why did my lights change?" was told shows it (its end is told too)
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ---- the settings ---------------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    @state.setter
    def state(self, value: str) -> None:
        before, self._state = self._state, value
        if before != value:
            signals.announce(self.m)        # (Home Assistant hears it through the manager: this module knows nothing of it)

    def signal(self) -> str:
        """What a listener may tell: "up", "down", or "" while it isn't known (off, still checking, or Windows can't say)."""
        return self._state if self._state in ("up", "down") and self.wanted() else ""

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("net_watch"))

    def light_id(self) -> str:
        light = clean_light(self.settings.get("net_watch_light"))
        return light if light in self.m.devices else ""

    def key_option(self) -> bool:
        """Does it show on a key of a keyboard (signalkeys.py)? With its switch on that counts as using it, with or without a light."""
        keys = getattr(self.m, "signalkeys", None)
        return bool(keys is not None and keys.uses("net"))

    def wanted(self) -> bool:
        return self.enabled() and (bool(self.light_id()) or self.key_option())

    def key_signal(self) -> bool:
        """Is the internet down long enough to show on a key now? (The light's own yielding doesn't matter here.)"""
        return self.wanted() and self._due(self._clock())

    def color(self) -> RGB:
        return signals.rgb("offline", self.m)      # (dim orange-red, or orange with "Color-blind friendly signals")

    # ---- the thread -----------------------------------------------------------------------

    def start(self) -> None:
        self.sync()

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the settings change."""
        if self._stop.is_set() or not self._threaded or not self.wanted():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="netwatch", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """A setting changed: start or stop watching, and move the light now (no question to Windows)."""
        self.sync()
        with self._lock:
            if self._stop.is_set():
                return
            if not self.wanted():
                self._reset()
            else:
                if self.state == "off":
                    self.state = "checking"
                self._settle(self._clock())

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._reset()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._guard:
                if not self.wanted():
                    self._thread = None
                    break
            try:
                self.poll()
            except Exception:
                log.exception("internet display: a look failed")
            self._stop.wait(POLL)
        with self._lock:
            if not self.wanted():
                self._reset()

    # ---- the look -------------------------------------------------------------------------

    def poll(self, now: float | None = None) -> str:
        """Ask Windows; show the change, if there is one. The state: up, down or unknown (off when not wanted)."""
        with self._lock:
            if self._stop.is_set() or not self.wanted():
                self._reset()
                return self.state
            now = self._clock() if now is None else now
            try:
                up = has_internet(int(self._read()))
            except Exception as e:
                self._cant_tell(e)
                return self.state
            if up:
                if self.state != "up" and self._said:
                    log.info("Internet is back")
                if self.state != "up" and self._told:
                    self.m.note("Internet is back", "Internet watch", self._told, "signal")
                self._told = []
                self.state, self._since, self._said, self._yielded = "up", None, False, False
            else:
                if self.state != "down":
                    self._since = now
                self.state = "down"
            self._settle(now)
            return self.state

    def _cant_tell(self, error: Exception) -> None:
        """Windows doesn't say: nothing to show, and what we showed is given back (we can't know it's still true)."""
        if self.state != "unknown":
            log.info("Can't tell whether the internet is up on this PC (%s)", error)
        self.state, self._since, self._said, self._yielded, self._told = "unknown", None, False, False, []
        self._give_back()
        self._key_refresh()

    def _reset(self) -> None:
        self._give_back()
        self.state, self._since, self._said, self._yielded, self._told = "off", None, False, False, []
        self._key_refresh()

    def _due(self, now: float) -> bool:
        return self.state == "down" and self._since is not None and now - self._since >= DOWN_AFTER

    def _key_refresh(self) -> None:
        keys = getattr(self.m, "signalkeys", None)
        if keys is not None:
            keys.refresh()          # (the key that shows it: signalkeys.py)

    def _settle(self, now: float) -> None:
        self._settle_light(now)
        self._key_refresh()

    def _settle_light(self, now: float) -> None:
        """Make the light match what is known: the warning when the internet has been down long enough,
        its own look otherwise."""
        if self._yielded and self._yielded_on != self.light_id():
            self._yielded = False           # (another light was chosen: that one hasn't been changed by you)
        target = self.light_id() if self._due(now) and not self._yielded and self.wanted() else ""
        if self.painted and self.painted != target:
            self._give_back()
        if not target:
            return
        m = self.m
        if self.painted == target:
            st = m.states.get(target)
            if st is not self._seen:
                if st is not None and st.on and st.mode == "effect" and st.effect == "music_show":
                    self._seen = st                 # (the light show started: the warning stays on top)
                    self._send(target, self.color())
                else:
                    self.painted, self._yielded, self._yielded_on = None, True, target     # (changed meanwhile: that is what shows)
            return
        if self._takeable(target) and self._send(target, self.color()):
            self.painted = target
            self._seen = m.states.get(target)
            dev = m.devices.get(target)
            log.info("Internet is down: showing it on %s", getattr(dev, "name", target))
            self._told = [target]
            m.note(f"Internet is down: showing it on {getattr(dev, 'name', target)}", "Internet watch", [target], "signal")
            self._said = True
        elif not self._said:
            log.info("Internet is down (no light can show it right now)")
            self._said = True

    def _in_front(self) -> set:
        """The lights something in front of this overlay holds: the one that shows the mute (micmute.py) and the one that
        shows you are busy (busy.py). Neither is in the set when it holds no light."""
        m = self.m
        busy = getattr(m, "busy", None)
        return {m.micmute.painted, busy.painted if busy is not None else None} - {None}

    def _takeable(self, dev_id: str) -> bool:
        """May this light take the color now: there, on, left to us, and nothing else holds it."""
        m = self.m
        dev, st = m.devices.get(dev_id), m.states.get(dev_id)
        if dev is None or st is None or not dev.online or not st.on:
            return False
        if dev_id in m.left_alone_ids() or dev_id in m._identifying or dev_id in self._in_front():
            return False
        return True

    def _give_back(self) -> None:
        dev_id, self.painted, self._seen = self.painted, None, None
        if dev_id:
            self._send(dev_id, None)

    # ---- showing it -----------------------------------------------------------------------

    def _send(self, dev_id: str, color: RGB | None) -> bool:
        """The color on the light (a plain, dim one), or with None its real state again."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            if worker is None or st is None:
                return False
            if color is not None and dev_id in self._in_front():
                return False                        # (the mute is red on this light, or you are busy: they keep it)
            if color is None and dev_id in self._in_front():
                return True                         # (nothing to give back over the red: the mute or busy lets go of it itself)
            if dev_id not in getattr(m, "_white", {}):      # (its Balance window is open: the color comes when it closes)
                back = st
                if color is None:
                    rain = getattr(m, "rainwatch", None)         # (the light also shows "rain on the way": it goes to the blue, not to its own look)
                    air = getattr(m, "airwatch", None)           # (or the poor air's color, behind that)
                    low = getattr(m, "battery", None)            # (or the low battery's amber, behind that)
                    back = ((rain.held(dev_id, st) if rain is not None else None) or (air.held(dev_id, st) if air is not None else None)
                            or (low.held(dev_id, st) if low is not None else None) or st)
                worker.submit(back if color is None else self._warning(st, color), instant=True)
        return True

    def _warning(self, st, color: RGB):
        """The state the light shows while it shows this: a plain, dim color of its own."""
        return st.patched({"on": True, "mode": "color", "color": rgb_to_hex(color), "pulse": 0,
                           "brightness": max(DIM_LEAST, min(st.brightness, DIM))})

    def effective(self, dev_id: str, st):
        """What this light shows now: the warning while it is the light that shows it, else what the next
        holder of a light makes of it (attention.py). The key overlays send a light "its state again" when
        their keys change, and the night limit sends it again under a new ceiling: for this light that has
        to be the warning (micmute.effective asks this)."""
        if st is not None and dev_id == self.painted and st is self._seen and dev_id not in self._in_front():
            return self._warning(st, self.color())
        rain = getattr(self.m, "rainwatch", None)           # (the next in line: rainwatch.py, which asks attention next)
        if rain is not None:
            return rain.effective(dev_id, st)
        attention = getattr(self.m, "attention", None)
        return attention.effective(dev_id, st) if attention is not None else st

    def repaint(self, dev_id: str) -> None:
        """The light that shows it came back (it was off line) and got its state: the warning again, over it.
        Takes no lock of ours: the manager calls it with its own lock held."""
        if dev_id == self.painted:
            self._send(dev_id, self.color())

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        with self._lock:
            state = self.state if self.wanted() else "off"
            down = max(0.0, self._clock() - self._since) if state == "down" and self._since is not None else 0.0
            text = {"up": "Internet: connected", "unknown": "Internet: can't tell on this PC", "checking": "Internet: checking",
                    "down": f"Internet: down for {how_long(down)}"}.get(state, "")
            return {"on": self.enabled(), "light": self.light_id(), "state": state, "text": text, "shown": bool(self.painted)}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        if not self.light_id():
            return "on (no light chosen)"
        return f"on (light {self.light_id()}; {self.state}" + ("; shown" if self.painted else "") + ")"
