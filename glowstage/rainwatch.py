"""One light that turns a soft, calm blue while rain is on the way (Setup → Automatic: "Show when rain is on the way").

For someone who cycles or walks: a glance at the light tells you to leave now or wait. Off until you switch it
on and pick a light.

  - The rain comes from Open-Meteo (https://open-meteo.com, free, no key), asked through the same place and
    the same fetch function as the "Weather outside" look (weather.py): the middle of your country from
    Windows' region, or the town you picked there. Only that place's two coordinates, rounded to 2 decimals
    (about a kilometer), are sent: nothing else about you. Glowstage is offline unless you ask for something,
    so this is opt-in: it asks only while the switch is on and a light is chosen, and never otherwise.
  - How often: when it starts, then every 10 minutes, on a thread of its own with a short timeout. A request
    that fails keeps the last answer for up to an hour (the forecast is still about the next hour); after that
    the light goes back to its own look and the setting says "Can't tell right now". After a failure the next
    try waits longer (10, 20, 40 minutes, at most an hour) so a network that is down isn't hammered, and the
    first good answer brings back the 10 minutes.
  - Rain means at least 0.1 mm in a 15-minute step that touches the next 30 minutes, or rain right now. The
    light goes back as soon as the forecast says it is dry (not when you step outside: only the forecast).
  - The forecast's times are real (UTC) seconds, compared with this PC's clock. A PC clock that is more than a
    quarter hour from the "now" Open-Meteo answers with can't place them, so the setting says "Can't tell right
    now" and the light keeps its own look, rather than show rain an hour early or late.
  - The color is a steady (no pulse), soft blue, never above 30% of the light and never above the light's own
    brightness (signals.py "rain"). Blue is fine with every kind of color blindness, so the color-blind setting
    changes nothing here.
  - "Why did my lights change?" gets two entries, marked as signals with no Undo step: "Rain on the way: showing
    it on <light>" when the light takes the blue and "No more rain expected" when the forecast turns dry (not
    one for every look, and none when no light could show it).

The rules of a light that is held are those of netwatch.py (and micmute.py before it): the light's worker is
handed a plain color and, afterwards, the light's real state again (nothing is saved: the look simply
continues); while the light is ours, manager.stream_targets skips it and the night limit applies to it (the
manager asks effective()); a light that is off stays off, one that is off line waits, a light you leave alone
is not used; a change made to the light meanwhile is its real state and shows at once (the blue lets go and
doesn't come back until the next time rain is on the way); only the start of the light show is taken back over.
Quiet hours do not hold it back: they are for what flashes by itself, and this is a steady color on a light
that is already on.

Four overlays (and the poor air outside behind them, airwatch.py) can want one light: the muted microphone (micmute.py), "I'm busy" (busy.py), no internet
(netwatch.py) and this. The order is mute, then busy, then no internet, then rain: the one in front keeps the
light and the others wait behind it without sending anything. This one stays "painted" while covered, so when
the one in front lets go, the light goes to the blue (the manager's effective() chain asks micmute, then busy,
then netwatch, then this), never to its own look in between.

It can't get stuck: switching the setting off, choosing another light, the app stopping, a forecast that
turns dry or is no longer known all give the light back at once (switching and choosing don't wait).
"""

from __future__ import annotations

import datetime
import logging
import math
import threading
import time

from . import signals
from .colors import RGB, rgb_to_hex
from .netwatch import DIM, DIM_LEAST, clean_light

log = logging.getLogger(__name__)

EVERY = 10 * 60         # seconds between two questions, at the most
STALE = 60 * 60         # seconds an answer is still trusted when the next ones fail
BACKOFF_MAX = 60 * 60   # the longest wait after failures
TICK = 5.0              # seconds between two looks at what is known (no question is asked for that)
WINDOW = 30 * 60        # "on the way" means within this many seconds
STEP = 15 * 60          # the forecast's steps are the rain of the 15 minutes before their time
CLOCK_SLACK = 15 * 60   # how far this PC's clock may be from Open-Meteo's "now" before the forecast can't be placed
THRESHOLD = 0.1       # mm in a step (or now) that counts as rain
MAX_MM = 1000.0         # (anything above is no measurement)


def retry_after(failures: int) -> float:
    """Seconds to wait after this many failed questions in a row: 10 minutes, then 20, 40, at most an hour."""
    return EVERY if failures <= 1 else min(EVERY * 2 ** (failures - 1), BACKOFF_MAX)


def _mm(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value) if 0 <= value <= MAX_MM else None


def parse(answer) -> dict | None:
    """What Open-Meteo's answer says: {current: mm or None, steps: [(time, mm)], offset: seconds or None}, or None when
    it isn't an answer we can use. `time` is the end of a 15-minute step (seconds since 1970). Steps with a missing,
    odd or negative number or time are left out; an answer without anything usable is None."""
    if not isinstance(answer, dict):
        return None
    cur = answer.get("current")
    current = _mm(cur.get("precipitation")) if isinstance(cur, dict) else None
    steps = []
    m15 = answer.get("minutely_15")
    if isinstance(m15, dict) and isinstance(m15.get("time"), list) and isinstance(m15.get("precipitation"), list):
        for t, mm in zip(m15["time"], m15["precipitation"]):
            mm = _mm(mm)
            if mm is None or isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or not 0 < t < 4e9:
                continue
            steps.append((float(t), mm))
    if current is None and not steps:
        return None
    offset = answer.get("utc_offset_seconds")
    offset = int(offset) if isinstance(offset, int) and not isinstance(offset, bool) and abs(offset) <= 14 * 3600 else None
    out = {"current": current, "steps": steps, "offset": offset}
    at = cur.get("time") if isinstance(cur, dict) else None
    if not isinstance(at, bool) and isinstance(at, (int, float)) and math.isfinite(at) and 0 < at < 4e9:
        out["at"] = float(at)               # (the quarter hour Open-Meteo calls now: tells a PC clock that is far off)
    return out


def judge(data: dict, wall: float, fetched: float) -> tuple[str, float | None]:
    """("now" | "soon" | "dry" | "unknown", when the rain starts: seconds since 1970) for an answer that was
    fetched at `fetched` (wall clock), looked at at `wall`. "unknown" when the answer says nothing about the
    next half hour (every step is past, or there are no steps and it isn't raining), and when this PC's clock
    is so far from Open-Meteo's "now" that the steps can't be placed (they would show rain an hour early or late)."""
    at = data.get("at")
    if at is not None and not -CLOCK_SLACK <= fetched - at <= STEP + CLOCK_SLACK:
        return "unknown", None
    if data["current"] is not None and data["current"] >= THRESHOLD and 0 <= wall - fetched <= STEP:
        return "now", wall
    first, covered = None, False
    for end, mm in data["steps"]:
        start = end - STEP
        if end <= wall or start >= wall + WINDOW:
            continue
        covered = True
        if mm >= THRESHOLD:
            if start <= wall:
                return "now", wall
            first = start if first is None else min(first, start)
    if first is not None:
        return "soon", first
    return ("dry", None) if covered else ("unknown", None)


def clock_text(when: float, offset: int | None) -> str:
    """"17:45" in the place's own time (Open-Meteo says its offset), else on this PC's clock."""
    if offset is not None:
        return (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=when + offset)).strftime("%H:%M")
    return datetime.datetime.fromtimestamp(when).strftime("%H:%M")


class RainWatch:
    def __init__(self, manager, fetch=None, place=None, clock=None, wall=None, threaded: bool = True):
        self.m = manager
        self._fetch = fetch                    # url -> dict; injectable, so tests never touch the network
        self._place = place                    # () -> (latitude, longitude); weather.py's by default
        self._clock = clock or time.monotonic  # pacing
        self._wall = wall or time.time         # what the forecast's times are compared with
        self._threaded = threaded
        self._state = "off"                    # off | checking | dry | soon | now | unknown
        self.painted: str | None = None        # the light that shows it now (its id)
        self.asked = 0                         # questions started (for the tests)
        self._seen = None                      # the state that light had when we took it
        self._data: dict | None = None         # the last answer (parse()) ...
        self._got: float = 0.0                 # ... when it arrived (clock) ...
        self._got_wall: float = 0.0            # ... and (wall clock)
        self._for: tuple[float, float] | None = None   # the place the answer is about
        self._next: float = 0.0                # the earliest time of the next question
        self._fails = 0                        # questions failed in a row
        self._around: str = ""                 # "17:45", when the state is "soon"
        self._when: float | None = None        # ... and when the rain starts (seconds since 1970), for a listener
        self._yielded = False                  # the light was changed meanwhile: not taken back until the rain is over ...
        self._yielded_on = ""                  # ... that light (choosing another one gives the rain a light you haven't touched)
        self._said = False                     # "Rain on the way" is in the log
        self._told: list[str] = []             # the light "Why did my lights change?" was told shows it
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

    def signal(self) -> tuple[str, float | None]:
        """What a listener may tell: ("dry" | "soon" | "now" | "", when the rain starts as seconds since 1970 or None).
        "" while it isn't known (off, still checking, or no usable forecast)."""
        state = self._state if self.wanted() else ""
        if state not in ("dry", "soon", "now"):
            return "", None
        return state, self._when if state == "soon" else None

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("rain_watch"))

    def light_id(self) -> str:
        light = clean_light(self.settings.get("rain_watch_light"))
        return light if light in self.m.devices else ""

    def key_option(self) -> bool:
        """Does it show on a key of a keyboard (signalkeys.py)? With its switch on that counts as using it, with or without a light."""
        keys = getattr(self.m, "signalkeys", None)
        return bool(keys is not None and keys.uses("rain"))

    def wanted(self) -> bool:
        return self.enabled() and (bool(self.light_id()) or self.key_option())

    def key_signal(self) -> bool:
        """Is rain on the way (or here) now, for a key to show?"""
        return self.wanted() and self.state in ("soon", "now")

    def color(self) -> RGB:
        return signals.rgb("rain", self.m)

    def place(self) -> tuple[float, float]:
        if self._place is not None:
            return self._place()
        _, lat, lon, _ = self.m.engine.weather.place()
        return lat, lon

    def _ask(self, url: str) -> dict:
        return self._fetch(url) if self._fetch is not None else self.m.engine.weather.fetch(url)

    def _url(self, lat: float, lon: float) -> str:
        return self.m.engine.weather.rain_url(lat, lon)

    # ---- the thread -----------------------------------------------------------------------

    def start(self) -> None:
        self.sync()

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the settings change."""
        if self._stop.is_set() or not self._threaded or not self.wanted():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="rainwatch", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """A setting changed: start or stop watching, and move the light now (no question to Open-Meteo)."""
        self.sync()
        with self._lock:
            if self._stop.is_set():
                return
            if not self.wanted():
                self._reset()
            else:
                if self.state == "off":
                    self.state = "checking"
                self._look(self._clock(), self._wall())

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
                log.exception("rain display: a look failed")
            self._stop.wait(TICK)
        with self._lock:
            if not self.wanted():
                self._reset()

    # ---- the look -------------------------------------------------------------------------

    def poll(self, now: float | None = None, wall: float | None = None) -> str:
        """Ask Open-Meteo when it is time (never when off or without a light); show what is known. Returns the state."""
        with self._lock:
            if self._stop.is_set() or not self.wanted():
                self._reset()
                return self.state
            now = self._clock() if now is None else now
            wall = self._wall() if wall is None else wall
            try:
                here = self.place()
            except Exception:
                here = None
            if here is not None and self._for != here:          # (another place: the old answer isn't its weather)
                self._data, self._for, self._next, self._fails = None, here, 0.0, 0
            due = here is not None and now >= self._next
            if due:
                self._next = now + EVERY           # (a question in flight is not asked twice)
                self.asked += 1
        if due:
            try:
                got = parse(self._ask(self._url(*here)))
                if got is None:
                    raise ValueError("no usable forecast in the answer")
                error = None
            except Exception as e:                  # (no network, no answer, nonsense: keep the last answer)
                got, error = None, e
            with self._lock:
                if self._stop.is_set() or not self.wanted() or self._for != here:
                    return self.state
                if got is not None:
                    self._data, self._got, self._got_wall, self._fails = got, now, wall, 0
                    self._next = now + EVERY
                else:
                    self._fails += 1
                    self._next = now + retry_after(self._fails)
                    log.info("No rain forecast: %s", error)
        with self._lock:
            if self._stop.is_set() or not self.wanted():
                self._reset()
                return self.state
            self._look(now, wall)
            return self.state

    def _look(self, now: float, wall: float) -> None:
        """What the last answer says now, and the light to match."""
        data = self._data
        if data is None or now - self._got > STALE:
            if data is not None:
                self._data = None                   # (too old to trust: let go, and say so)
            state, when = ("unknown", None) if (self._fails or data is not None) else ("checking", None)
        else:
            state, when = judge(data, wall, self._got_wall)
        if state == "dry" and self.state in ("soon", "now") and self._told:
            self.m.note("No more rain expected", "Rain watch", self._told, "signal")
            log.info("No more rain expected")
            self._told = []
        if state in ("dry", "unknown", "checking"):
            self._said = False
        if state == "dry":
            self._yielded = False                   # (the next rain is shown again)
        self._around = clock_text(when, (data or {}).get("offset")) if state == "soon" and when is not None and data else ""
        if state in ("unknown", "checking", "off"):
            self._told = []
        when = when if state == "soon" else None
        if when != self._when:
            self._when = when
            signals.announce(self.m)
        self.state = state
        self._settle()

    def _reset(self) -> None:
        self._give_back()
        self._when = None
        self.state, self._said, self._yielded, self._told, self._around = "off", False, False, [], ""
        self._data, self._for, self._next, self._fails = None, None, 0.0, 0     # (nothing is kept while it is off)
        self._key_refresh()

    def _key_refresh(self) -> None:
        keys = getattr(self.m, "signalkeys", None)
        if keys is not None:
            keys.refresh()          # (the key that shows it: signalkeys.py)

    def _settle(self) -> None:
        self._settle_light()
        self._key_refresh()

    def _settle_light(self) -> None:
        """Make the light match what is known: the blue while rain is on the way, its own look otherwise."""
        if self._yielded and self._yielded_on != self.light_id():
            self._yielded = False                   # (another light was chosen: that one hasn't been changed by you)
        target = self.light_id() if self.state in ("soon", "now") and not self._yielded and self.wanted() else ""
        if self.painted and self.painted != target:
            self._give_back()
        if not target:
            return
        m = self.m
        if self.painted == target:
            st = m.states.get(target)
            if st is not self._seen:
                if st is not None and st.on and st.mode == "effect" and st.effect == "music_show":
                    self._seen = st                 # (the light show started: the blue stays on top)
                    self._send(target, self.color())
                else:
                    self.painted, self._yielded, self._yielded_on = None, True, target     # (changed meanwhile: that is what shows)
            return
        if self._takeable(target) and self._send(target, self.color()):
            self.painted = target
            self._seen = m.states.get(target)
            dev = m.devices.get(target)
            log.info("Rain on the way: showing it on %s", getattr(dev, "name", target))
            self._told = [target]
            m.note(f"Rain on the way: showing it on {getattr(dev, 'name', target)}", "Rain watch", [target], "signal")
            self._said = True
        elif not self._said:
            log.info("Rain on the way (no light can show it right now)")
            self._said = True

    def _takeable(self, dev_id: str) -> bool:
        """May this light take the color now: there, on and left to us. (When the mute or no internet has it, this
        takes it all the same and waits behind: sending nothing, but ready the moment the one in front lets go.)"""
        m = self.m
        dev, st = m.devices.get(dev_id), m.states.get(dev_id)
        if dev is None or st is None or not dev.online or not st.on:
            return False
        return dev_id not in m.left_alone_ids() and dev_id not in m._identifying

    def _covered(self, dev_id: str) -> bool:
        """Does something in front of this overlay hold the light (the mute, busy, or no internet)?"""
        net, busy = getattr(self.m, "netwatch", None), getattr(self.m, "busy", None)
        return (dev_id == self.m.micmute.painted or (busy is not None and dev_id == busy.painted)
                or (net is not None and dev_id == net.painted))

    def _give_back(self) -> None:
        dev_id, self.painted, self._seen = self.painted, None, None
        if dev_id:
            self._send(dev_id, None)

    # ---- showing it -----------------------------------------------------------------------

    def _send(self, dev_id: str, color: RGB | None) -> bool:
        """The color on the light (a plain, soft one), or with None its real state again."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            if worker is None or st is None:
                return False
            if self._covered(dev_id):
                return True                         # (the mute or no internet has the light: it keeps it, and gives back what's right itself)
            if dev_id not in getattr(m, "_white", {}):      # (its Balance window is open: the color comes when it closes)
                air, low = getattr(m, "airwatch", None), getattr(m, "battery", None)    # (the light also shows poor air or the low battery: it goes to that color, not to its own look)
                back = (air.held(dev_id, st) if air is not None else None) or (low.held(dev_id, st) if low is not None else None) or st
                worker.submit(back if color is None else self._blue(st, color), instant=True)
        return True

    def _blue(self, st, color: RGB):
        """The state the light shows while it shows this: a plain, soft color of its own."""
        return st.patched({"on": True, "mode": "color", "color": rgb_to_hex(color), "pulse": 0,
                           "brightness": max(DIM_LEAST, min(st.brightness, DIM))})

    def held(self, dev_id: str, st):
        """The blue state when this light is the light that shows it and nothing has changed it, else None.
        (netwatch.py and micmute.py ask: when they let go of a shared light it goes to this, not to its own look.)"""
        if st is not None and dev_id == self.painted and st is self._seen:
            return self._blue(st, self.color())
        return None

    def effective(self, dev_id: str, st):
        """What this light shows now: the blue while it is the light that shows it, else what the next holder of
        a light makes of it (attention.py). The key overlays send a light "its state again" when their keys
        change, and the night limit sends it again under a new ceiling: for this light that has to be the blue."""
        if not self._covered(dev_id):
            blue = self.held(dev_id, st)
            if blue is not None:
                return blue
        air = getattr(self.m, "airwatch", None)             # (the next in line: airwatch.py, which asks battery.py next)
        if air is not None:
            return air.effective(dev_id, st)
        low = getattr(self.m, "battery", None)
        if low is not None:
            return low.effective(dev_id, st)
        attention = getattr(self.m, "attention", None)
        return attention.effective(dev_id, st) if attention is not None else st

    def repaint(self, dev_id: str) -> None:
        """The light that shows it came back (it was off line) and got its state: the blue again, over it.
        Takes no lock of ours: the manager calls it with its own lock held."""
        if dev_id == self.painted:
            self._send(dev_id, self.color())

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        with self._lock:
            state = self.state if self.wanted() else "off"
            text = {"dry": "Dry for the next 30 minutes", "now": "Raining now", "unknown": "Can't tell right now",
                    "soon": f"Rain expected around {self._around}" if self._around else "Rain expected soon"}.get(state, "")
            return {"on": self.enabled(), "light": self.light_id(), "state": state, "text": text, "shown": bool(self.painted)}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        if not self.light_id():
            return "on (no light chosen)"
        return f"on (light {self.light_id()}; {self.state}" + ("; shown" if self.painted else "") + ")"
